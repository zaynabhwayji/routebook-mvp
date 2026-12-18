"""R1, step 1: a supervisor creates the van day (TDD UI-01)."""

from django.db import IntegrityError, transaction
from django.utils import timezone

from operations.permissions import is_driver, is_supervisor
from routebook.models import VanDay

from .errors import ServiceConflict, ServicePermissionError, ServiceValidationError


def open_day(user, van, driver, product):
    """
    Create today's day for ``van`` in status CREATED and return ``(day, created)``.

    * Only a supervisor may open a day, and ``driver`` must be in the Driver group.
    * The business date is always today in Asia/Beirut (``timezone.localdate()``);
      it is never taken from the browser.
    * Opening the same van again today with the same driver and product returns
      the existing day (``created=False``), so a double-submitted form is harmless.
      Any other clash (different driver/product, already closed today, another
      day of this van still open) raises ServiceConflict.
    """
    if not is_supervisor(user):
        raise ServicePermissionError("Only a supervisor can open a van day.")
    if not is_driver(driver):
        raise ServiceValidationError(f"{driver} is not a driver.")
    if not van.active:
        raise ServiceValidationError(f"Van {van.code} is not active.")
    if not product.active:
        raise ServiceValidationError(f"Product {product.sku} is not active.")

    today = timezone.localdate()

    with transaction.atomic():
        # The van's day that is still open (any date), or else today's closed day.
        existing = (
            VanDay.objects.select_for_update()
            .filter(van=van)
            .exclude(status=VanDay.Status.CLOSED)
            .first()
        ) or VanDay.objects.select_for_update().filter(van=van, day_date=today).first()

        if existing is not None:
            if existing.status == VanDay.Status.CLOSED:
                raise ServiceConflict(f"Van {van.code} already closed its day for {today}.")
            if existing.day_date != today:
                raise ServiceConflict(
                    f"Van {van.code} still has an open day from {existing.day_date}. "
                    "Close it before opening a new one."
                )
            if existing.driver_id != driver.pk or existing.product_id != product.pk:
                raise ServiceConflict(
                    f"Van {van.code} is already open today with another driver or product."
                )
            return existing, False

        try:
            with transaction.atomic():
                day = VanDay.objects.create(
                    van=van,
                    product=product,
                    driver=driver,
                    opened_by=user,
                    day_date=today,
                    status=VanDay.Status.CREATED,
                )
        except IntegrityError:
            # Another request created the day between our check and our insert;
            # the unique constraints rejected the second one.
            raise ServiceConflict(
                f"Van {van.code} was just opened by another request. Reload the page."
            )
        return day, True
