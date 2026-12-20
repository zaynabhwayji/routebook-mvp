
"""
Forms check the shape of the input only (type, range, required).
Business rules live in operations/services.
"""

import uuid
from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.utils import timezone

from operations.permissions import DRIVER_GROUP
from routebook.models import Customer, Product, Sale, Van

MAX_LOAD_QUANTITY = 100_000
MAX_INT32 = 2_147_483_647
MAX_CASH_AMOUNT = Decimal("21474836.47")


class StyledForm(forms.Form):
    """Adds Bootstrap classes and phone-friendly input hints to every widget."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.HiddenInput):
                continue
            if isinstance(widget, forms.Select):
                widget.attrs.setdefault("class", "form-select")
            else:
                widget.attrs.setdefault("class", "form-control")
            if isinstance(field, forms.IntegerField):
                widget.attrs.setdefault("inputmode", "numeric")
                widget.attrs.setdefault("step", "1")
            elif isinstance(field, forms.DecimalField):
                widget.attrs.setdefault("inputmode", "decimal")
                widget.attrs.setdefault("step", "0.01")


class OpenDayForm(StyledForm):
    van = forms.ModelChoiceField(queryset=Van.objects.filter(active=True).order_by("code"))
    driver = forms.ModelChoiceField(
        queryset=get_user_model()
        .objects.filter(is_active=True, groups__name=DRIVER_GROUP)
        .order_by("username")
    )
    product = forms.ModelChoiceField(
        queryset=Product.objects.filter(active=True).order_by("sku")
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # In the one-van, one-product pilot, pre-select the only choice.
        for name in ("van", "driver", "product"):
            choices = list(self.fields[name].queryset[:2])
            if len(choices) == 1:
                self.fields[name].initial = choices[0].pk


class LoadForm(StyledForm):
    # IntegerField rejects blanks, text and decimals such as "2.5".
    quantity = forms.IntegerField(
        min_value=1,
        max_value=MAX_LOAD_QUANTITY,
        error_messages={
            "required": "Enter the number of units to load.",
            "invalid": "Quantity must be a whole number.",
            "min_value": "Quantity must be at least 1.",
        },
    )


class SaleForm(StyledForm):
    customer = forms.ModelChoiceField(
        queryset=Customer.objects.filter(active=True).order_by("code"),
        error_messages={"required": "Select a customer."},
    )

    quantity = forms.IntegerField(
        min_value=1,
        error_messages={
            "required": "Enter the quantity.",
            "invalid": "Quantity must be a whole number.",
            "min_value": "Quantity must be at least 1.",
        },
    )

    cash_received = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        max_value=MAX_CASH_AMOUNT,
        error_messages={
            "required": "Enter the cash received.",
            "invalid": "Enter a valid amount, for example 15.50.",
            "min_value": "Cash received must be greater than zero.",
            "max_value": "Cash amount is too large.",
        },
    )

    request_token = forms.UUIDField(
        widget=forms.HiddenInput,
        initial=uuid.uuid4,
    )


class SaleCorrectionForm(StyledForm):
    """Correct one known sale (TDD UI-05: /days/<day>/sales/<sale>/correct/)."""

    replacement_customer = forms.ModelChoiceField(
        queryset=Customer.objects.filter(active=True).order_by("code"),
        label="Correct customer",
        error_messages={"required": "Select the correct customer."},
    )

    replacement_quantity = forms.IntegerField(
        min_value=1,
        max_value=MAX_INT32,
        label="Correct quantity",
        error_messages={
            "required": "Enter the correct quantity.",
            "invalid": "Quantity must be a whole number.",
            "min_value": "Quantity must be at least 1.",
            "max_value": "Quantity is too large.",
        },
    )

    replacement_cash_received = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        max_value=MAX_CASH_AMOUNT,
        label="Correct cash received (USD)",
        error_messages={
            "required": "Enter the cash received.",
            "invalid": "Enter a valid amount, for example 15.50.",
            "min_value": "Cash must be greater than zero.",
            "max_value": "Cash amount is too large.",
        },
    )

    reason = forms.CharField(
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
        label="Reason for correction",
        error_messages={
            "required": "Enter a reason for this correction.",
            "max_length": "Reason cannot exceed 500 characters.",
        },
    )

    request_token = forms.UUIDField(
        widget=forms.HiddenInput,
        initial=uuid.uuid4,
    )


class CorrectionForm(SaleCorrectionForm):
    """Same as SaleCorrectionForm, with the sale picked from a list of the day's posted sales."""

    original_sale = forms.ModelChoiceField(
        queryset=Sale.objects.none(),
        label="Sale to correct",
        error_messages={"required": "Select the sale to correct."},
    )

    field_order = [
        "original_sale",
        "replacement_customer",
        "replacement_quantity",
        "replacement_cash_received",
        "reason",
        "request_token",
    ]

    def __init__(self, *args, day=None, **kwargs):
        super().__init__(*args, **kwargs)

        if day is not None:
            self.fields["original_sale"].queryset = (
                Sale.objects.filter(
                    day=day,
                    status=Sale.Status.POSTED,
                )
                .select_related("customer", "product")
                .order_by("-created_at")
            )
            self.fields["original_sale"].label_from_instance = _sale_label


def _sale_label(sale):
    total = f"${sale.total_cents // 100}.{sale.total_cents % 100:02d}"
    when = timezone.localtime(sale.created_at).strftime("%H:%M")
    return f"{when} · {sale.customer.display_name} · {sale.quantity} units · {total}"


class ReconciliationForm(StyledForm):
    counted_qty = forms.IntegerField(
        min_value=0,
        max_value=MAX_INT32,
        label="Physical stock count",
        error_messages={
            "required": "Enter the physical stock count.",
            "invalid": "Stock count must be a whole number.",
            "min_value": "Stock count cannot be negative.",
            "max_value": "Stock count is too large.",
        },
    )

    counted_cash = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.00"),
        max_value=MAX_CASH_AMOUNT,
        label="Physical cash count (USD)",
        error_messages={
            "required": "Enter the physical cash count.",
            "invalid": "Enter a valid amount, for example 15.50.",
            "min_value": "Cash count cannot be negative.",
            "max_value": "Cash amount is too large.",
        },
    )

    reason = forms.CharField(
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
        label="Variance explanation (if applicable)",
    )
