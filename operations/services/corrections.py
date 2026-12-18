
"""Business service for correcting a posted cash sale."""

import hashlib
import json
import uuid

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum

from operations.permissions import is_supervisor
from routebook.models import (
    CashMovement,
    Correction,
    Customer,
    Payment,
    Reconciliation,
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


def _correction_fingerprint(
    user,
    original_sale_id,
    replacement_customer_id,
    replacement_quantity,
    replacement_cash_received_cents,
    reason,
):
    payload = {
        "actor_id": str(user.pk),
        "original_sale_id": str(original_sale_id),
        "replacement_customer_id": str(replacement_customer_id),
        "replacement_quantity": replacement_quantity,
        "replacement_cash_received_cents": replacement_cash_received_cents,
        "reason": reason,
    }

    canonical_payload = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    )

    return hashlib.sha256(
        canonical_payload.encode("utf-8")
    ).hexdigest()


def correct_sale(
    user,
    original_sale_id,
    replacement_customer_id,
    replacement_quantity,
    replacement_cash_received_cents,
    reason,
    request_token,
):
    """
    Reverse one posted sale and create its replacement atomically.

    Only a supervisor can correct a sale.
    Corrections are allowed only while the VanDay is ACTIVE
    and before reconciliation.

    Returns:
        (correction, created)
    """

    # 1. Permission check.
    if not is_supervisor(user):
        raise ServicePermissionError(
            "Only a supervisor can correct a sale."
        )

    # 2. Validate quantity.
    if (
        isinstance(replacement_quantity, bool)
        or not isinstance(replacement_quantity, int)
    ):
        raise ServiceValidationError(
            "Replacement quantity must be a whole number."
        )

    if replacement_quantity < 1:
        raise ServiceValidationError(
            "Replacement quantity must be at least 1."
        )

    if replacement_quantity > MAX_INTEGER_VALUE:
        raise ServiceValidationError(
            "Replacement quantity exceeds the maximum supported value."
        )

    # 3. Validate cash.
    if (
        isinstance(replacement_cash_received_cents, bool)
        or not isinstance(replacement_cash_received_cents, int)
    ):
        raise ServiceValidationError(
            "Replacement cash must be a whole number of cents."
        )

    if replacement_cash_received_cents < 1:
        raise ServiceValidationError(
            "Replacement cash must be greater than zero."
        )

    if replacement_cash_received_cents > MAX_INTEGER_VALUE:
        raise ServiceValidationError(
            "Replacement cash exceeds the maximum supported amount."
        )

    # 4. Validate reason.
    if not isinstance(reason, str) or not reason.strip():
        raise ServiceValidationError(
            "A correction reason is required."
        )

    reason = reason.strip()

    if len(reason) > 500:
        raise ServiceValidationError(
            "Correction reason cannot exceed 500 characters."
        )

    # 5. Validate idempotency token.
    if not isinstance(request_token, uuid.UUID):
        raise ServiceValidationError(
            "A valid request token is required."
        )

    fingerprint = _correction_fingerprint(
        user,
        original_sale_id,
        replacement_customer_id,
        replacement_quantity,
        replacement_cash_received_cents,
        reason,
    )

    try:
        with transaction.atomic():

            # 6. Return an existing correction for a genuine retry.
            existing_correction = Correction.objects.filter(
                request_token=request_token
            ).first()

            if existing_correction is not None:
                if existing_correction.request_fingerprint != fingerprint:
                    raise ServiceConflict(
                        "This request token was already used "
                        "with different correction data."
                    )

                return existing_correction, False

            # 7. Read the day ID first, then lock the day before the sale.
            try:
                sale_reference = Sale.objects.only("day_id").get(
                    pk=original_sale_id
                )

                day = (
                    VanDay.objects
                    .select_for_update()
                    .get(pk=sale_reference.day_id)
                )

                original_sale = (
                    Sale.objects
                    .select_for_update()
                    .select_related("product")
                    .get(pk=original_sale_id)
                )

            except (
                Sale.DoesNotExist,
                VanDay.DoesNotExist,
                ValidationError,
                ValueError,
                TypeError,
            ):
                raise ServiceValidationError(
                    "The original sale does not exist."
                )

            # 8. The day must still be active.
            if day.status != VanDay.Status.ACTIVE:
                raise ServiceConflict(
                    "A sale can only be corrected while its van day is active."
                )

            # 9. Reconciliation freezes the day's financial and stock records.
            if Reconciliation.objects.filter(day=day).exists():
                raise ServiceConflict(
                    "A sale cannot be corrected after reconciliation."
                )

            # 10. The original sale must still be posted.
            if original_sale.status != Sale.Status.POSTED:
                raise ServiceConflict(
                    "Only a posted sale can be corrected."
                )

            # 11. A sale can only be corrected once.
            if Correction.objects.filter(
                original_sale=original_sale
            ).exists():
                raise ServiceConflict(
                    "This sale has already been corrected."
                )

            # 12. Validate replacement customer.
            try:
                customer = Customer.objects.get(
                    pk=replacement_customer_id,
                    active=True,
                )
            except (
                Customer.DoesNotExist,
                ValidationError,
                ValueError,
                TypeError,
            ):
                raise ServiceValidationError(
                    "The replacement customer does not exist or is inactive."
                )

            # 13. Keep the original sale's recorded product and price.
            product = original_sale.product
            unit_price_cents = original_sale.unit_price_cents
            replacement_total = (
                replacement_quantity * unit_price_cents
            )

            if replacement_total > MAX_INTEGER_VALUE:
                raise ServiceValidationError(
                    "Replacement total exceeds the maximum supported amount."
                )

            # 14. Require exact full cash payment.
            if replacement_cash_received_cents != replacement_total:
                raise ServiceValidationError(
                    f"Full cash payment is required. "
                    f"Expected {replacement_total} cents."
                )

            # 15. Calculate stock after reversing the original sale.
            current_stock = (
                StockMovement.objects
                .filter(day=day)
                .aggregate(total=Sum("delta_qty"))["total"] or 0
            )

            available_after_reversal = (
                current_stock + original_sale.quantity
            )

            if replacement_quantity > available_after_reversal:
                raise ServiceConflict(
                    "Insufficient stock for the replacement sale. "
                    f"Available after reversal: "
                    f"{available_after_reversal} units."
                )

            # 16. Reverse the original stock movement.
            StockMovement.objects.create(
                day=day,
                sale=original_sale,
                kind=StockMovement.Kind.SALE_REVERSAL,
                delta_qty=original_sale.quantity,
                actor=user,
            )

            # 17. Reverse the original cash receipt.
            CashMovement.objects.create(
                day=day,
                sale=original_sale,
                kind=CashMovement.Kind.RECEIPT_REVERSAL,
                delta_cents=-original_sale.total_cents,
                actor=user,
            )

            # 18. Mark the original sale as reversed.
            # The database trigger permits only this status transition.
            original_sale.status = Sale.Status.REVERSED
            original_sale.save(update_fields=["status"])

            # 19. Create the replacement sale.
            # Its idempotency token belongs to the Correction row.
            replacement_sale = Sale.objects.create(
                day=day,
                customer=customer,
                product=product,
                quantity=replacement_quantity,
                unit_price_cents=unit_price_cents,
                total_cents=replacement_total,
                status=Sale.Status.POSTED,
                request_token=None,
                request_fingerprint=None,
                actor=user,
            )

            # 20. Record replacement payment.
            Payment.objects.create(
                sale=replacement_sale,
                amount_cents=replacement_total,
                method=Payment.Method.CASH,
                actor=user,
            )

            # 21. Record replacement stock movement.
            StockMovement.objects.create(
                day=day,
                sale=replacement_sale,
                kind=StockMovement.Kind.SALE,
                delta_qty=-replacement_quantity,
                actor=user,
            )

            # 22. Record replacement cash receipt.
            CashMovement.objects.create(
                day=day,
                sale=replacement_sale,
                kind=CashMovement.Kind.RECEIPT,
                delta_cents=replacement_total,
                actor=user,
            )

            # 23. Link the original and replacement sales.
            correction = Correction.objects.create(
                original_sale=original_sale,
                replacement_sale=replacement_sale,
                reason=reason,
                actor=user,
                request_token=request_token,
                request_fingerprint=fingerprint,
            )

            return correction, True

    except IntegrityError:
        # The transaction has rolled back before this handler runs.
        # This handles a concurrent submission using the same token.
        existing_correction = Correction.objects.filter(
            request_token=request_token
        ).first()

        if existing_correction is None:
            raise

        if existing_correction.request_fingerprint != fingerprint:
            raise ServiceConflict(
                "This request token was already used "
                "with different correction data."
            )

        return existing_correction, False
