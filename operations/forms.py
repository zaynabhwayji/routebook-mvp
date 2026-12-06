"""
Forms check the shape of the input only (type, range, required).
Business rules live in operations/services.
"""

from django import forms
from django.contrib.auth import get_user_model

from operations.permissions import DRIVER_GROUP
from routebook.models import Product, Van

MAX_LOAD_QUANTITY = 100_000


class OpenDayForm(forms.Form):
    van = forms.ModelChoiceField(queryset=Van.objects.filter(active=True).order_by("code"))
    driver = forms.ModelChoiceField(
        queryset=get_user_model()
        .objects.filter(is_active=True, groups__name=DRIVER_GROUP)
        .order_by("username")
    )
    product = forms.ModelChoiceField(
        queryset=Product.objects.filter(active=True).order_by("sku")
    )


class LoadForm(forms.Form):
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
