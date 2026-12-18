from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from routebook.models import (
    CashMovement,
    Reconciliation,
    StockMovement,
    VanDay,
)

from operations.permissions import is_supervisor
from operations.services.errors import (
    ServiceConflict,
    ServicePermissionError,
    ServiceValidationError,
)


MAX_INT32 = 2_147_483_647
MAX_REASON_LENGTH = 500


def _validate_count(value, field_name):
    """
    Validate a physical count or cash count.
    Values must be non-negative whole integers within PostgreSQL INTEGER range.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ServiceValidationError(
            f"{field_name} must be a whole number."
        )

    if value < 0:
        raise ServiceValidationError(
            f"{field_name} cannot be negative."
        )

    if value > MAX_INT32:
        raise ServiceValidationError(
            f"{field_name} is too large."
        )


def _calculate_expected_stock(day):
    return (
        StockMovement.objects.filter(day=day).aggregate(
            total=Sum("delta_qty")
        )["total"]
        or 0
    )


def _calculate_expected_cash(day):
    return (
        CashMovement.objects.filter(day=day).aggregate(
            total=Sum("delta_cents")
        )["total"]
        or 0
    )


def close_day(
    user,
    day_id,
    counted_qty,
    counted_cash_cents,
    reason="",
):
    """
    Finalize reconciliation and close a van day atomically.

    Only supervisors can close a day.
    Expected values are recalculated from immutable ledgers.
    Physical counts never modify ledger balances.

    Returns:
        (reconciliation, created)
    """

    # 1. Permission check
    if not is_supervisor(user):
        raise ServicePermissionError(
            "Only supervisors can reconcile and close a day."
        )

    # 2. Validate physical counts
    _validate_count(counted_qty, "Counted quantity")
    _validate_count(counted_cash_cents, "Counted cash")

    # 3. Validate reason
    if not isinstance(reason, str):
        raise ServiceValidationError("Reason must be text.")

    reason = reason.strip()

    if len(reason) > MAX_REASON_LENGTH:
        raise ServiceValidationError(
            f"Reason cannot exceed {MAX_REASON_LENGTH} characters."
        )

    with transaction.atomic():

        # 4. Lock the day to serialize concurrent operations
        try:
            day = (
                VanDay.objects.select_for_update()
                .get(pk=day_id)
            )
        except VanDay.DoesNotExist:
            raise ServiceValidationError("Van day not found.")

        # 5. The day must be ACTIVE
        if day.status != "ACTIVE":
            raise ServiceConflict(
                "Only an active van day can be reconciled."
            )

        # 6. Prevent duplicate reconciliation
        if Reconciliation.objects.filter(day=day).exists():
            raise ServiceConflict(
                "This van day has already been reconciled."
            )

        # 7. Recalculate expected values from ledgers
        expected_qty = _calculate_expected_stock(day)
        expected_cash = _calculate_expected_cash(day)

        # 8. Calculate signed variances
        stock_variance = counted_qty - expected_qty
        cash_variance = counted_cash_cents - expected_cash

        has_variance = (
            stock_variance != 0
            or cash_variance != 0
        )

        # 9. Require a reason if there is any discrepancy
        if has_variance and not reason:
            raise ServiceValidationError(
                "A reason is required when stock or cash has a variance."
            )

        status = (
            "WITH_VARIANCE"
            if has_variance
            else "MATCHED"
        )

        # 10. Save reconciliation snapshot
        try:
            reconciliation = Reconciliation.objects.create(
                day=day,
                expected_qty=expected_qty,
                counted_qty=counted_qty,
                expected_cash_cents=expected_cash,
                counted_cash_cents=counted_cash_cents,
                stock_variance=stock_variance,
                cash_variance_cents=cash_variance,
                status=status,
                reason=reason,
                actor=user,
            )
        except IntegrityError:
            raise ServiceConflict(
                "This van day has already been reconciled."
            )

        # 11. Close the day in the same transaction
        day.status = "CLOSED"
        day.closed_at = timezone.now()
        day.save(update_fields=["status", "closed_at"])

        return reconciliation, True
