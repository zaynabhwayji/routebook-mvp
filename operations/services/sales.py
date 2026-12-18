"""Business service for recording a sale with full cash payment."""

import hashlib
import json
import uuid

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum

from operations.permissions import is_driver
from routebook.models import (
    CashMovement,
    Customer,
    Payment,
    Sale,
    StockMovement,
    VanDay,
)

from .errors import (
    ServiceConflict,
    ServicePermissionError,
    ServiceValidationError,
)


MAX_INTEGER_VALUE = 2_147_483_647


def _sale_fingerprint(
    user,
    day_id,
    customer_id,
    quantity,
    cash_received_cents,
):
    """
    Create a SHA-256 fingerprint from the submitted sale data.

    It distinguishes a genuine retry from reuse of the same
    request token with different data.
    """
    payload = {
        "actor_id": str(user.pk),
        "day_id": str(day_id),
        "customer_id": str(customer_id),
        "quantity": quantity,
        "cash_received_cents": cash_received_cents,
    }

    canonical_payload = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    )

    return hashlib.sha256(
        canonical_payload.encode("utf-8")
    ).hexdigest()


def post_cash_sale(
    user,
    day_id,
    customer_id,
    quantity,
    cash_received_cents,
    request_token,
):
    """
    Record one sale and its full cash payment atomically.

    Only the assigned driver can post a sale for an ACTIVE VanDay.

    The sale price is read from the day's product in the database.

    The service creates:
        - Sale
        - Payment
        - StockMovement
        - CashMovement

    The request token prevents duplicate sales when a form is
    submitted more than once.

    Returns:
        (sale, created)
    """

    # 1. Check the user's role.
    if not is_driver(user):
        raise ServicePermissionError(
            "Only a driver can record a sale."
        )

    # 2. Validate quantity.
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        raise ServiceValidationError(
            "Quantity must be a whole number."
        )

    if quantity < 1:
        raise ServiceValidationError(
            "Quantity must be at least 1."
        )

    if quantity > MAX_INTEGER_VALUE:
        raise ServiceValidationError(
            "Quantity exceeds the maximum supported value."
        )

    # 3. Validate cash received.
    if (
        isinstance(cash_received_cents, bool)
        or not isinstance(cash_received_cents, int)
    ):
        raise ServiceValidationError(
            "Cash received must be a whole number of cents."
        )

    if cash_received_cents < 1:
        raise ServiceValidationError(
            "Cash received must be greater than zero."
        )

    if cash_received_cents > MAX_INTEGER_VALUE:
        raise ServiceValidationError(
            "Cash received exceeds the maximum supported amount."
        )

    # 4. Validate request token.
    if not isinstance(request_token, uuid.UUID):
        raise ServiceValidationError(
            "A valid request token is required."
        )

    fingerprint = _sale_fingerprint(
        user,
        day_id,
        customer_id,
        quantity,
        cash_received_cents,
    )

    try:
        with transaction.atomic():

            # 5. Lock the day to prevent concurrent overselling.
            try:
                day = (
                    VanDay.objects
                    .select_for_update()
                    .get(pk=day_id)
                )
            except (
                VanDay.DoesNotExist,
                ValidationError,
                ValueError,
                TypeError,
            ):
                raise ServiceValidationError(
                    "This van day does not exist."
                )

            # 6. Verify that the driver owns this day.
            if day.driver_id != user.pk:
                raise ServicePermissionError(
                    "You are not assigned to this van day."
                )

            # 7. Check whether this request was already processed.
            existing_sale = Sale.objects.filter(
                request_token=request_token
            ).first()

            if existing_sale is not None:
                if existing_sale.request_fingerprint != fingerprint:
                    raise ServiceConflict(
                        "This request token was already used "
                        "with different sale data."
                    )

                return existing_sale, False

            # 8. Only an ACTIVE day can accept a new sale.
            if day.status != VanDay.Status.ACTIVE:
                raise ServiceConflict(
                    "This van day is not active."
                )

            # 9. Validate the day's product.
            product = day.product

            if not product.active:
                raise ServiceValidationError(
                    "This product is inactive."
                )

            # 10. Validate the customer.
            try:
                customer = Customer.objects.get(
                    pk=customer_id,
                    active=True,
                )
            except (
                Customer.DoesNotExist,
                ValidationError,
                ValueError,
                TypeError,
            ):
                raise ServiceValidationError(
                    "This customer does not exist or is inactive."
                )

            # 11. Calculate the total using the database price.
            unit_price_cents = product.unit_price_cents
            total_cents = quantity * unit_price_cents

            # IntegerField uses a signed 32-bit integer in PostgreSQL.
            if total_cents > MAX_INTEGER_VALUE:
                raise ServiceValidationError(
                    "Sale total exceeds the maximum supported amount."
                )

            # 12. Require full cash payment.
            if cash_received_cents != total_cents:
                raise ServiceValidationError(
                    f"Full cash payment is required. "
                    f"Expected {total_cents} cents."
                )

            # 13. Calculate available stock from the ledger.
            available_qty = (
                day.stock_movements.aggregate(
                    total=Sum("delta_qty")
                )["total"] or 0
            )

            if quantity > available_qty:
                raise ServiceConflict(
                    f"Insufficient stock. "
                    f"Available: {available_qty} units."
                )

            # 14. Create the sale.
            sale = Sale.objects.create(
                day=day,
                customer=customer,
                product=product,
                quantity=quantity,
                unit_price_cents=unit_price_cents,
                total_cents=total_cents,
                status=Sale.Status.POSTED,
                request_token=request_token,
                request_fingerprint=fingerprint,
                actor=user,
            )

            # 15. Record the full cash payment.
            Payment.objects.create(
                sale=sale,
                amount_cents=total_cents,
                method=Payment.Method.CASH,
                actor=user,
            )

            # 16. Remove sold units from the stock ledger.
            StockMovement.objects.create(
                day=day,
                sale=sale,
                kind=StockMovement.Kind.SALE,
                delta_qty=-quantity,
                actor=user,
            )

            # 17. Add received cash to the cash ledger.
            CashMovement.objects.create(
                day=day,
                sale=sale,
                kind=CashMovement.Kind.RECEIPT,
                delta_cents=total_cents,
                actor=user,
            )

            return sale, True

    except IntegrityError:
        # A concurrent request may have inserted the same unique token.
        # The atomic transaction has already been rolled back here.
        existing_sale = Sale.objects.filter(
            request_token=request_token
        ).first()

        if existing_sale is None:
            raise

        if existing_sale.request_fingerprint != fingerprint:
            raise ServiceConflict(
                "This request token was already used "
                "with different sale data."
            )

        return existing_sale, False
