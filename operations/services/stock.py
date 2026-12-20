"""R1, step 2: the supervisor loads the van (TDD UI-02), plus ledger balances."""

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from operations.permissions import is_supervisor
from routebook.models import CashMovement, StockMovement, VanDay

from .errors import ServiceConflict, ServicePermissionError, ServiceValidationError


def available_stock(day):
    """Units on the van: the sum of the day's stock ledger (TDD D-02, no cached counter)."""
    return day.stock_movements.aggregate(total=Sum("delta_qty"))["total"] or 0


def expected_cash_cents(day):
    """Cash the driver should hold: the sum of the day's cash ledger, in cents."""
    return (
        CashMovement.objects.filter(day=day).aggregate(total=Sum("delta_cents"))["total"]
        or 0
    )


def load_stock(user, day_id, quantity):
    """
    Record the day's single initial load and return ``(movement, created)``.

    Idempotent (PRD R1): if the day already has a LOAD with the same quantity,
    the existing movement is returned with ``created=False`` and no stock is
    added. A LOAD with a different quantity raises ServiceConflict (review A2).

    Runs in one transaction with the VanDay row locked, so two concurrent
    loads for the same day are serialised and only one can insert.
    """
    if not is_supervisor(user):
        raise ServicePermissionError("Only a supervisor can load a van.")
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        raise ServiceValidationError("Quantity must be a whole number.")
    if quantity < 1:
        raise ServiceValidationError("Quantity must be at least 1.")

    with transaction.atomic():
        try:
            day = VanDay.objects.select_for_update().get(pk=day_id)
        except VanDay.DoesNotExist:
            raise ServiceValidationError("This van day does not exist.")

        if day.status == VanDay.Status.CLOSED:
            raise ServiceConflict("This day is closed. Nothing can be loaded.")

        existing = day.stock_movements.filter(kind=StockMovement.Kind.LOAD).first()
        if existing is not None:
            if existing.delta_qty == quantity:
                return existing, False
            raise ServiceConflict(
                f"This van was already loaded with {existing.delta_qty} units. "
                f"A second load of {quantity} was not added."
            )

        movement = StockMovement.objects.create(
            day=day,
            kind=StockMovement.Kind.LOAD,
            delta_qty=quantity,
            actor=user,
        )
        day.status = VanDay.Status.ACTIVE
        day.activated_at = timezone.now()
        day.save(update_fields=["status", "activated_at"])
        return movement, True
