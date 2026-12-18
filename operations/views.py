"""
R1 views (TDD UI-01 to UI-03). Each view: check login and role, validate the
form, call one service, then redirect (Post/Redirect/Get) or show the error.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from operations.forms import ( CorrectionForm, LoadForm, OpenDayForm, ReconciliationForm, SaleForm,)
from operations.permissions import can_view_day, is_driver, is_supervisor
from operations.services.errors import ServiceError
from operations.services.stock import available_stock, load_stock
from operations.services.van_day import open_day
from routebook.models import (CashMovement,Correction,Reconciliation, VanDay,)


from operations.services.sales import post_cash_sale
from operations.services.corrections import correct_sale
from operations.services.reconciliation import close_day

def _see_other(to, *args):
    """303 redirect, so a browser refresh after a POST never re-submits it."""
    response = redirect(to, *args)
    response.status_code = 303
    return response


def _day_context(request, day, load_form=None, sale_form=None, correction_form=None, reconciliation_form=None,):
    assigned_driver = (
        is_driver(request.user)
        and day.driver_id == request.user.pk
    )
    supervisor = is_supervisor(request.user)

    reconciliation = (
        Reconciliation.objects.filter(day=day).first()
    )

    return {
        "day": day,
        "available": available_stock(day),
        "movements": day.stock_movements.select_related("actor").order_by("seq"),
        "cash_movements": (
            day.cash_movements
            .select_related("actor")
            .order_by("seq")
        ),
        "can_load": is_supervisor(request.user) and day.status == VanDay.Status.CREATED,
        "load_form": load_form or LoadForm(),

        "can_sell": (
            assigned_driver
            and day.status == VanDay.Status.ACTIVE
        ),
        "sale_form": sale_form or SaleForm(),
        "sales": (
            day.sales
            .select_related(
                "customer",
                "product",
                "actor",
                "payment",
            )
            .order_by("-created_at")
        ),
        "can_correct": (
            supervisor
            and day.status == VanDay.Status.ACTIVE
            and reconciliation is None
        ),
        "correction_form": (
            correction_form
            or CorrectionForm(day=day)
        ),
        "can_reconcile": (
            supervisor
            and day.status == VanDay.Status.ACTIVE
            and reconciliation is None
        ),
        "reconciliation_form": (
            reconciliation_form or ReconciliationForm()
        ),
        "reconciliation": reconciliation,
        "corrections": (
            Correction.objects
            .filter(original_sale__day=day)
            .select_related(
                "original_sale__customer",
                "replacement_sale__customer",
                "actor",
            )
            .order_by("-created_at")
        ),
    }


@login_required
def home(request):
    if is_supervisor(request.user):
        days = (
            VanDay.objects
            .select_related("van", "driver", "product")
            .order_by("-day_date", "-created_at")
        )

        return render(
            request,
            "operations/home.html",
            {"days": days},
        )

    if is_driver(request.user):
        day = (
            VanDay.objects.filter(driver=request.user)
            .exclude(status=VanDay.Status.CLOSED)
            .order_by("-day_date")
            .first()
        )

        if day:
            return redirect("day_detail", day.pk)

        return render(request, "operations/no_day.html")

    raise PermissionDenied


@login_required
@require_http_methods(["GET", "POST"])
def day_new(request):
    """UI-01: the supervisor picks the van, driver and product for today."""
    if not is_supervisor(request.user):
        raise PermissionDenied

    form = OpenDayForm(request.POST or None)
    status = 200

    if request.method == "POST":
        if form.is_valid():
            try:
                day, created = open_day(request.user, **form.cleaned_data)
            except ServiceError as error:
                form.add_error(None, error.message)
                status = error.status_code
            else:
                if created:
                    messages.success(request, f"Day opened for {day.van.code}. Now load the van.")
                else:
                    messages.info(request, f"{day.van.code} is already open today.")
                return _see_other("day_detail", day.pk)
        else:
            status = 400

    open_days = (
        VanDay.objects.exclude(status=VanDay.Status.CLOSED)
        .select_related("van", "driver", "product")
        .order_by("van__code")
    )

    return render(
        request,
        "operations/day_new.html",
        {"form": form, "open_days": open_days},
        status=status,
    )


@login_required
def day_detail(request, day_id):
    """UI-03: status and van stock of one day, for a supervisor or its driver."""
    day = get_object_or_404(VanDay.objects.select_related("van", "driver", "product"), pk=day_id)
    if not can_view_day(request.user, day):
        raise PermissionDenied
    return render(request, "operations/day_detail.html", _day_context(request, day))


@login_required
@require_POST
def day_load(request, day_id):
    """UI-02: the supervisor records the day's initial load."""
    if not is_supervisor(request.user):
        raise PermissionDenied

    day = get_object_or_404(
        VanDay.objects.select_related("van", "driver", "product"),
        pk=day_id,
    )

    form = LoadForm(request.POST)

    if not form.is_valid():
        return render(
            request,
            "operations/day_detail.html",
            _day_context(request, day, load_form=form),
            status=400,
        )

    quantity = form.cleaned_data["quantity"]

    try:
        movement, created = load_stock(
            request.user,
            day.pk,
            quantity,
        )
    except ServiceError as error:
        form.add_error(None, error.message)
        day.refresh_from_db()

        return render(
            request,
            "operations/day_detail.html",
            _day_context(request, day, load_form=form),
            status=error.status_code,
        )

    if created:
        messages.success(
            request,
            f"Loaded {quantity} units of {day.product.sku}.",
        )
    else:
        messages.info(
            request,
            "Nothing was added.",
        )

    return _see_other("day_detail", day.pk)




@login_required
@require_POST
def sale_create(request, day_id):
    """The assigned driver records a fully paid cash sale."""
    if not is_driver(request.user):
        raise PermissionDenied

    day = get_object_or_404(
        VanDay.objects.select_related("van", "driver", "product"),
        pk=day_id,
    )

    if day.driver_id != request.user.pk:
        raise PermissionDenied

    form = SaleForm(request.POST)

    if not form.is_valid():
        return render(
            request,
            "operations/day_detail.html",
            _day_context(request, day, sale_form=form),
            status=400,
        )

    data = form.cleaned_data
    cash_cents = int(data["cash_received"] * 100)

    try:
        sale, created = post_cash_sale(
            user=request.user,
            day_id=day.pk,
            customer_id=data["customer"].pk,
            quantity=data["quantity"],
            cash_received_cents=cash_cents,
            request_token=data["request_token"],
        )
    except ServiceError as error:
        form.add_error(None, error.message)
        day.refresh_from_db()

        return render(
            request,
            "operations/day_detail.html",
            _day_context(request, day, sale_form=form),
            status=error.status_code,
        )

    if created:
        messages.success(request, "Sale recorded successfully.")
    else:
        messages.info(request, "This sale was already recorded.")

    return _see_other("day_detail", day.pk)
@login_required
@require_POST
def sale_correct(request, day_id):
    """A supervisor corrects a previously posted sale."""
    if not is_supervisor(request.user):
        raise PermissionDenied

    day = get_object_or_404(VanDay, pk=day_id)
    form = CorrectionForm(request.POST, day=day)

    if not form.is_valid():
        return render(
            request,
            "operations/day_detail.html",
            _day_context(request, day, correction_form=form),
            status=400,
        )

    data = form.cleaned_data
    cash_cents = int(data["replacement_cash_received"] * 100)

    try:
        correction, created = correct_sale(
            user=request.user,
            original_sale_id=data["original_sale"].pk,
            replacement_customer_id=data["replacement_customer"].pk,
            replacement_quantity=data["replacement_quantity"],
            replacement_cash_received_cents=cash_cents,
            reason=data["reason"],
            request_token=data["request_token"],
        )
    except ServiceError as error:
        form.add_error(None, error.message)
        day.refresh_from_db()

        return render(
            request,
            "operations/day_detail.html",
            _day_context(request, day, correction_form=form),
            status=error.status_code,
        )

    if created:
        messages.success(request, "Sale corrected successfully.")
    else:
        messages.info(request, "This correction was already recorded.")

    return _see_other("day_detail", day.pk)
@login_required
@require_POST
def day_reconcile(request, day_id):
    """A supervisor closes the day using the counted stock and cash."""
    if not is_supervisor(request.user):
        raise PermissionDenied

    day = get_object_or_404(VanDay, pk=day_id)
    form = ReconciliationForm(request.POST)

    if not form.is_valid():
        return render(
            request,
            "operations/day_detail.html",
            _day_context(request, day, reconciliation_form=form),
            status=400,
        )

    data = form.cleaned_data
    cash_cents = int(data["counted_cash"] * 100)

    try:
        reconciliation, created = close_day(
            user=request.user,
            day_id=day.pk,
            counted_qty=data["counted_qty"],
            counted_cash_cents=cash_cents,
            reason=data["reason"],
        )
    except ServiceError as error:
        form.add_error(None, error.message)
        day.refresh_from_db()

        return render(
            request,
            "operations/day_detail.html",
            _day_context(request, day, reconciliation_form=form),
            status=error.status_code,
        )

    if created:
        messages.success(
            request,
            f"Day closed. Reconciliation status: {reconciliation.get_status_display()}.",
        )
    else:
        messages.info(request, "This day was already reconciled.")

    return _see_other("day_detail", day.pk)