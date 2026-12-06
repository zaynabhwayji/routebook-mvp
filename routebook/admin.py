from django.contrib import admin

from .models import (
    CashMovement,
    Correction,
    Customer,
    Payment,
    Product,
    Reconciliation,
    Sale,
    StockMovement,
    Van,
    VanDay,
)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("sku", "name", "unit_price_cents", "active")


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("code", "display_name", "active")


@admin.register(Van)
class VanAdmin(admin.ModelAdmin):
    list_display = ("code", "active")


class ReadOnlyAdmin(admin.ModelAdmin):
    """
    View-only admin for ledger tables.

    The database triggers already reject UPDATE and DELETE on these rows;
    hiding the add/change/delete buttons keeps the admin honest about that.
    Rows are created only by the application's services.
    """

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(VanDay)
class VanDayAdmin(ReadOnlyAdmin):
    list_display = ("van", "day_date", "status", "driver")
    list_filter = ("status",)


@admin.register(Sale)
class SaleAdmin(ReadOnlyAdmin):
    list_display = ("id", "day", "customer", "quantity", "total_cents", "status")
    list_filter = ("status",)


@admin.register(StockMovement)
class StockMovementAdmin(ReadOnlyAdmin):
    list_display = ("seq", "day", "kind", "delta_qty", "created_at")
    list_filter = ("kind",)


@admin.register(CashMovement)
class CashMovementAdmin(ReadOnlyAdmin):
    list_display = ("seq", "day", "kind", "delta_cents", "created_at")
    list_filter = ("kind",)


@admin.register(Payment)
class PaymentAdmin(ReadOnlyAdmin):
    list_display = ("sale", "amount_cents", "method", "actor", "created_at")


@admin.register(Correction)
class CorrectionAdmin(ReadOnlyAdmin):
    list_display = ("original_sale", "replacement_sale", "actor", "created_at")


@admin.register(Reconciliation)
class ReconciliationAdmin(ReadOnlyAdmin):
    list_display = ("day", "status", "stock_variance", "cash_variance_cents")
    list_filter = ("status",)
