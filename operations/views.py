"""
RouteBook views (TDD §5, UI-01 to UI-07).

Each view: check login and role, validate the form, call one service, then
redirect with 303 (Post/Redirect/Get) or show the form again with the error.
Services repeat every critical check, so a hidden button is never the only
protection (TDD §6.3).
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from operations.forms import (
    CorrectionForm,
    LoadForm,
    OpenDayForm,
    ReconciliationForm,
    SaleCorrectionForm,
    SaleForm,
)
from operations.permissions import can_view_day, is_driver, is_supervisor
from operations.services.corrections import correct_sale
from operations.services.errors import ServiceError
from operations.services.reconciliation import close_day
from operations.services.sales import post_cash_sale
from operations.services.stock import available_stock, expected_cash_cents, load_stock
from operations.services.van_day import open_day
from routebook.models import Correction, Reconciliation, Sale, VanDay


def _see_other(to, *args):
    """303 redirect, so a browser refresh after a POST never re-submits it."""
    response = redirect(to, *args)
    response.status_code = 303
    return response


def _to_cents(amount):
    """Form DecimalFields hold USD with two decimals; services take integer cents."""
    return int(amount * 100)


def _get_day(day_id):
    return get_object_or_404(
        VanDay.objects.select_related("van", "driver", "product"), pk=day_id
    )


def _day_context(
    request,
    day,
    load_form=None,
    sale_form=None,
    correction_form=None,
    reconciliation_form=None,
):
    supervisor = is_supervisor(request.user)
    assigned_driver = is_driver(request.user) and day.driver_id == request.user.pk
    reconciliation = Reconciliation.objects.filter(day=day).first()
    is_active = day.status == VanDay.Status.ACTIVE
    open_for_changes = is_active and reconciliation is None

    sales = day.sales.select_related(
        "customer", "product", "actor", "payment", "correction", "replaces"
    ).order_by("-created_at")

    return {
        "day": day,
        "is_supervisor": supervisor,
        "is_assigned_driver": assigned_driver,
        "available": available_stock(day),
        "expected_cash": expected_cash_cents(day),
        "sales": sales,
        "posted_sales_count": sum(1 for s in sales if s.status == Sale.Status.POSTED),
        "reconciliation": reconciliation,
        # Actions offered on the page (each one is checked again on POST).
        "can_load": supervisor and day.status == VanDay.Status.CREATED,
        "load_form": load_form or LoadForm(),
        "can_sell": assigned_driver and is_active,
        "sale_form": sale_form or SaleForm(),
        "can_correct": supervisor and open_for_changes,
        "correction_form": correction_form or CorrectionForm(day=day),
        "can_reconcile": supervisor and open_for_changes,
        "reconciliation_form": reconciliation_form or ReconciliationForm(),
        "corrections_count": Correction.objects.filter(original_sale__day=day).count(),
    }


def _render_day(request, day, status=200, **forms):
    return render(
        request,
        "operations/day_detail.html",
        _day_context(request, day, **forms),
        status=status,
    )


# ---------------------------------------------------------------------------
# Home
# ---------------------------------------------------------------------------


@login_required
def home(request):
    if is_supervisor(request.user):
        days = list(
            VanDay.objects.select_related("van", "driver", "product", "reconciliation")
            .order_by("-day_date", "-created_at")
        )
        for day in days:
            day.stock_now = available_stock(day)
            day.cash_now = expected_cash_cents(day)
        open_days = [d for d in days if d.status != VanDay.Status.CLOSED]
        return render(
            request,
            "operations/home.html",
            {"days": days, "open_days": open_days},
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

        recent = (
            VanDay.objects.filter(driver=request.user, status=VanDay.Status.CLOSED)
            .select_related("van", "product")
            .order_by("-day_date")[:5]
        )
        return render(request, "operations/no_day.html", {"recent_days": recent})

    raise PermissionDenied


# ---------------------------------------------------------------------------
# R1: open and load a van day
# ---------------------------------------------------------------------------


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
                    messages.success(
                        request, f"Day opened for {day.van.code}. Now load the van."
                    )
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
    """UI-03: balances and actions of one day, for a supervisor or its driver."""
    day = _get_day(day_id)
    if not can_view_day(request.user, day):
        raise PermissionDenied
    return _render_day(request, day)


@login_required
@require_POST
def day_load(request, day_id):
    """UI-02: the supervisor records the day's initial load."""
    if not is_supervisor(request.user):
        raise PermissionDenied

    day = _get_day(day_id)
    form = LoadForm(request.POST)
    if not form.is_valid():
        return _render_day(request, day, status=400, load_form=form)

    quantity = form.cleaned_data["quantity"]
    try:
        _, created = load_stock(request.user, day.pk, quantity)
    except ServiceError as error:
        form.add_error(None, error.message)
        day.refresh_from_db()
        return _render_day(request, day, status=error.status_code, load_form=form)

    if created:
        messages.success(request, f"Loaded {quantity} units of {day.product.sku}.")
    else:
        messages.info(request, "This van was already loaded. Nothing was added.")
    return _see_other("day_detail", day.pk)


# ---------------------------------------------------------------------------
# R2: record a sale with full cash payment
# ---------------------------------------------------------------------------


@login_required
@require_POST
def sale_create(request, day_id):
    """UI-04: the assigned driver records a fully paid cash sale."""
    if not is_driver(request.user):
        raise PermissionDenied

    day = _get_day(day_id)
    if day.driver_id != request.user.pk:
        raise PermissionDenied

    form = SaleForm(request.POST)
    if not form.is_valid():
        return _render_day(request, day, status=400, sale_form=form)

    data = form.cleaned_data
    try:
        sale, created = post_cash_sale(
            user=request.user,
            day_id=day.pk,
            customer_id=data["customer"].pk,
            quantity=data["quantity"],
            cash_received_cents=_to_cents(data["cash_received"]),
            request_token=data["request_token"],
        )
    except ServiceError as error:
        form.add_error(None, error.message)
        day.refresh_from_db()
        return _render_day(request, day, status=error.status_code, sale_form=form)

    if created:
        messages.success(
            request,
            f"Sale recorded: {sale.quantity} units to {sale.customer.display_name}, "
            f"${sale.total_cents // 100}.{sale.total_cents % 100:02d} cash.",
        )
    else:
        messages.info(request, "Sale already recorded. Nothing was added.")
    return _see_other("day_detail", day.pk)


# ---------------------------------------------------------------------------
# R4: correct a sale without erasing history
# ---------------------------------------------------------------------------


def _run_correction(request, day, original_sale_id, data):
    """Call the service; return (correction, created) or raise ServiceError."""
    return correct_sale(
        user=request.user,
        original_sale_id=original_sale_id,
        replacement_customer_id=data["replacement_customer"].pk,
        replacement_quantity=data["replacement_quantity"],
        replacement_cash_received_cents=_to_cents(data["replacement_cash_received"]),
        reason=data["reason"],
        request_token=data["request_token"],
    )


def _correction_done(request, created):
    if created:
        messages.success(request, "Correction saved; audit details are on the audit page.")
    else:
        messages.info(request, "This correction was already recorded.")


@login_required
@require_http_methods(["GET", "POST"])
def sale_correct_one(request, day_id, sale_id):
    """UI-05: reverse one posted sale and record its replacement, with a reason."""
    if not is_supervisor(request.user):
        raise PermissionDenied

    day = _get_day(day_id)
    sale = get_object_or_404(
        Sale.objects.select_related("customer", "product", "actor"), pk=sale_id, day=day
    )

    status = 200
    if request.method == "POST":
        form = SaleCorrectionForm(request.POST)
        if form.is_valid():
            try:
                _, created = _run_correction(request, day, sale.pk, form.cleaned_data)
            except ServiceError as error:
                form.add_error(None, error.message)
                status = error.status_code
            else:
                _correction_done(request, created)
                return _see_other("day_detail", day.pk)
        else:
            status = 400
    else:
        form = SaleCorrectionForm(
            initial={
                "replacement_customer": sale.customer_id,
                "replacement_quantity": sale.quantity,
            }
        )

    reconciled = Reconciliation.objects.filter(day=day).exists()
    return render(
        request,
        "operations/sale_correct.html",
        {
            "day": day,
            "sale": sale,
            "form": form,
            "available": available_stock(day),
            "can_correct": (
                day.status == VanDay.Status.ACTIVE
                and not reconciled
                and sale.status == Sale.Status.POSTED
            ),
        },
        status=status,
    )


@login_required
@require_POST
def sale_correct(request, day_id):
    """UI-05 (list form): same as sale_correct_one, with the sale chosen in the form."""
    if not is_supervisor(request.user):
        raise PermissionDenied

    day = _get_day(day_id)
    form = CorrectionForm(request.POST, day=day)
    if not form.is_valid():
        return _render_day(request, day, status=400, correction_form=form)

    try:
        _, created = _run_correction(
            request, day, form.cleaned_data["original_sale"].pk, form.cleaned_data
        )
    except ServiceError as error:
        form.add_error(None, error.message)
        day.refresh_from_db()
        return _render_day(request, day, status=error.status_code, correction_form=form)

    _correction_done(request, created)
    return _see_other("day_detail", day.pk)


# ---------------------------------------------------------------------------
# R3: reconcile and close the day
# ---------------------------------------------------------------------------


@login_required
@require_POST
def day_reconcile(request, day_id):
    """UI-06: the supervisor closes the day using the counted stock and cash."""
    if not is_supervisor(request.user):
        raise PermissionDenied

    day = _get_day(day_id)
    form = ReconciliationForm(request.POST)
    if not form.is_valid():
        return _render_day(request, day, status=400, reconciliation_form=form)

    data = form.cleaned_data
    try:
        reconciliation, created = close_day(
            user=request.user,
            day_id=day.pk,
            counted_qty=data["counted_qty"],
            counted_cash_cents=_to_cents(data["counted_cash"]),
            reason=data["reason"],
        )
    except ServiceError as error:
        form.add_error(None, error.message)
        day.refresh_from_db()
        return _render_day(
            request, day, status=error.status_code, reconciliation_form=form
        )

    if created:
        messages.success(
            request,
            f"Day closed. Reconciliation status: {reconciliation.get_status_display()}.",
        )
    else:
        messages.info(request, "This day was already reconciled.")
    return _see_other("day_detail", day.pk)


# ---------------------------------------------------------------------------
# UI-07: audit trail
# ---------------------------------------------------------------------------


@login_required
def day_audit(request, day_id):
    """UI-07: the full stock/cash ledger and correction trail (supervisor only)."""
    if not is_supervisor(request.user):
        raise PermissionDenied

    day = _get_day(day_id)

    stock_movements = list(
        day.stock_movements.select_related("actor", "sale__customer").order_by("seq")
    )
    cash_movements = list(
        day.cash_movements.select_related("actor", "sale__customer").order_by("seq")
    )

    running = 0
    for movement in stock_movements:
        running += movement.delta_qty
        movement.balance = running
    running = 0
    for movement in cash_movements:
        running += movement.delta_cents
        movement.balance = running

    corrections = (
        Correction.objects.filter(original_sale__day=day)
        .select_related(
            "original_sale__customer",
            "replacement_sale__customer",
            "actor",
            "original_sale__actor",
        )
        .order_by("created_at")
    )

    return render(
        request,
        "operations/day_audit.html",
        {
            "day": day,
            "stock_movements": stock_movements,
            "cash_movements": cash_movements,
            "corrections": corrections,
            "sales": day.sales.select_related("customer", "actor", "payment").order_by(
                "created_at"
            ),
            "reconciliation": Reconciliation.objects.filter(day=day)
            .select_related("actor")
            .first(),
            "available": available_stock(day),
            "expected_cash": expected_cash_cents(day),
        },
    )
