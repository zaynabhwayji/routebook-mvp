"""
RouteBook domain models (RB-6).

Design rules used everywhere in this file:

* Primary keys are UUIDs (``uuid.uuid4``) so ids cannot be guessed or counted.
* Money is stored as whole cents in integer columns, never floats.
* ``created_at`` is filled by PostgreSQL itself (``db_default=Now()``), so the
  timestamp comes from the database clock, not from the app server.
* Every foreign key uses ``on_delete=PROTECT``: a row that is referenced by
  the ledger can never be deleted by accident.
* ``choices=`` on a field is only checked by Django forms; it adds nothing to
  the database. That is why every status/kind field also has an explicit
  ``CheckConstraint`` that PostgreSQL enforces on every INSERT/UPDATE.
* Ledger tables (StockMovement, CashMovement, Payment, Correction,
  Reconciliation) are append-only. That is enforced by database triggers in
  migration 0003, not by this Python code.
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Now

# Regex meaning "contains at least one non-whitespace character".
# Used in CHECK constraints so "", "   " and similar are rejected.
NOT_BLANK = r"\S"


def next_value_from(sequence_name):
    """
    SQL ``nextval('<sequence_name>')`` used as a column default.

    The ``seq`` columns of the two movement ledgers get their value from a
    PostgreSQL sequence (created in migration 0001). A sequence hands out
    strictly increasing numbers, which gives a reliable insertion order even
    when two rows have the same ``created_at`` timestamp.
    """
    return models.Func(
        models.Value(sequence_name),
        function="nextval",
        output_field=models.BigIntegerField(),
    )


STOCK_MOVEMENT_SEQUENCE = "routebook_stock_movement_seq"
CASH_MOVEMENT_SEQUENCE = "routebook_cash_movement_seq"


# ---------------------------------------------------------------------------
# Master data
# ---------------------------------------------------------------------------


class Product(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sku = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=200)
    unit_price_cents = models.IntegerField()
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            # A product can never be sold for free or for a negative price.
            models.CheckConstraint(
                condition=Q(unit_price_cents__gt=0),
                name="product_unit_price_positive",
            ),
            models.CheckConstraint(
                condition=Q(sku__regex=NOT_BLANK), name="product_sku_not_blank"
            ),
            models.CheckConstraint(
                condition=Q(name__regex=NOT_BLANK), name="product_name_not_blank"
            ),
        ]

    def __str__(self):
        return f"{self.sku} {self.name}"


class Customer(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=32, unique=True)
    display_name = models.CharField(max_length=200)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(code__regex=NOT_BLANK), name="customer_code_not_blank"
            ),
            models.CheckConstraint(
                condition=Q(display_name__regex=NOT_BLANK),
                name="customer_display_name_not_blank",
            ),
        ]

    def __str__(self):
        return f"{self.code} {self.display_name}"


class Van(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=32, unique=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(code__regex=NOT_BLANK), name="van_code_not_blank"
            ),
        ]

    def __str__(self):
        return self.code


# ---------------------------------------------------------------------------
# Van day: one working day of one van
# ---------------------------------------------------------------------------


class VanDay(models.Model):
    class Status(models.TextChoices):
        CREATED = "CREATED", "Created"
        ACTIVE = "ACTIVE", "Active"
        CLOSED = "CLOSED", "Closed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    van = models.ForeignKey(Van, on_delete=models.PROTECT, related_name="days")
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name="van_days"
    )
    driver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="driven_van_days",
    )
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="opened_van_days",
    )
    day_date = models.DateField()
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.CREATED
    )
    created_at = models.DateTimeField(db_default=Now(), editable=False)
    activated_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # Only the three known statuses may be stored.
            models.CheckConstraint(
                condition=Q(status__in=["CREATED", "ACTIVE", "CLOSED"]),
                name="vanday_status_valid",
            ),
            # A van works at most one day per calendar date.
            models.UniqueConstraint(
                fields=["van", "day_date"], name="vanday_unique_van_date"
            ),
            # A van can have at most one day that is not closed yet
            # (partial unique index: only rows with status != CLOSED count).
            models.UniqueConstraint(
                fields=["van"],
                condition=~Q(status="CLOSED"),
                name="vanday_one_open_day_per_van",
            ),
            # closed_at is set exactly when the day is CLOSED, never otherwise.
            models.CheckConstraint(
                condition=(
                    Q(status="CLOSED", closed_at__isnull=False)
                    | (~Q(status="CLOSED") & Q(closed_at__isnull=True))
                ),
                name="vanday_closed_at_iff_closed",
            ),
        ]
        indexes = [
            # Fast lookup of "the driver's active day".
            models.Index(fields=["driver", "status"], name="vanday_driver_status_idx"),
        ]

    def __str__(self):
        return f"{self.van} {self.day_date} ({self.status})"


# ---------------------------------------------------------------------------
# Sales and payments
# ---------------------------------------------------------------------------


class Sale(models.Model):
    class Status(models.TextChoices):
        POSTED = "POSTED", "Posted"
        REVERSED = "REVERSED", "Reversed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    day = models.ForeignKey(VanDay, on_delete=models.PROTECT, related_name="sales")
    customer = models.ForeignKey(
        Customer, on_delete=models.PROTECT, related_name="sales"
    )
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sales")
    quantity = models.IntegerField()
    # Price copied from the product at the moment of sale, so later price
    # changes do not rewrite history.
    unit_price_cents = models.IntegerField()
    total_cents = models.IntegerField()
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.POSTED
    )
    # Idempotency key sent by the client. NULL only for replacement sales
    # created by a Correction (the Correction row carries the token instead).
    request_token = models.UUIDField(unique=True, null=True, blank=True)
    # SHA-256 hex of the request body, to detect a reused token with a
    # different payload.
    request_fingerprint = models.CharField(max_length=64, null=True, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales"
    )
    created_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=["POSTED", "REVERSED"]),
                name="sale_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0), name="sale_quantity_positive"
            ),
            models.CheckConstraint(
                condition=Q(unit_price_cents__gt=0),
                name="sale_unit_price_positive",
            ),
            # The stored total must always equal quantity x unit price.
            models.CheckConstraint(
                condition=Q(total_cents=F("quantity") * F("unit_price_cents")),
                name="sale_total_matches",
            ),
            # Token and fingerprint come as a pair: both set or both NULL.
            models.CheckConstraint(
                condition=(
                    Q(request_token__isnull=True, request_fingerprint__isnull=True)
                    | Q(request_token__isnull=False, request_fingerprint__isnull=False)
                ),
                name="sale_token_fingerprint_pair",
            ),
        ]
        indexes = [
            models.Index(fields=["day", "created_at"], name="sale_day_created_idx"),
        ]

    def __str__(self):
        return f"Sale {self.id} {self.quantity} x {self.product_id} ({self.status})"


class Payment(models.Model):
    class Method(models.TextChoices):
        CASH = "CASH", "Cash"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # One payment per sale (OneToOneField = unique foreign key).
    sale = models.OneToOneField(
        Sale, on_delete=models.PROTECT, related_name="payment"
    )
    amount_cents = models.IntegerField()
    method = models.CharField(
        max_length=16, choices=Method.choices, default=Method.CASH
    )
    # Who took the cash: the driver for a sale, the supervisor for the
    # replacement sale of a correction (review item C5).
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="payments"
    )
    created_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(amount_cents__gt=0), name="payment_amount_positive"
            ),
            # MVP accepts cash only.
            models.CheckConstraint(
                condition=Q(method="CASH"), name="payment_method_cash_only"
            ),
        ]

    def __str__(self):
        return f"Payment {self.amount_cents} for {self.sale_id}"


# ---------------------------------------------------------------------------
# Ledgers
# ---------------------------------------------------------------------------


class StockMovement(models.Model):
    """
    One line of the van's stock ledger. Stock on hand is SUM(delta_qty).

    LOAD          +qty  goods loaded onto the van at the start of the day
    SALE          -qty  goods leaving the van with a sale
    SALE_REVERSAL +qty  goods coming back because a sale was reversed
    """

    class Kind(models.TextChoices):
        LOAD = "LOAD", "Load"
        SALE = "SALE", "Sale"
        SALE_REVERSAL = "SALE_REVERSAL", "Sale reversal"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seq = models.BigIntegerField(
        unique=True,
        editable=False,
        db_default=next_value_from(STOCK_MOVEMENT_SEQUENCE),
    )
    # No product column: the product is the day's product (VanDay.product).
    # Storing it here too would allow a movement for a different SKU, which
    # Django cannot prevent without a composite foreign key (review item A3).
    day = models.ForeignKey(
        VanDay, on_delete=models.PROTECT, related_name="stock_movements"
    )
    sale = models.ForeignKey(
        Sale,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="stock_movements",
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    delta_qty = models.IntegerField()
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="stock_movements",
    )
    created_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(kind__in=["LOAD", "SALE", "SALE_REVERSAL"]),
                name="stockmove_kind_valid",
            ),
            # Sign of the quantity and presence of a sale depend on the kind:
            #   LOAD: positive, no sale;  SALE: negative, with sale;
            #   SALE_REVERSAL: positive, with sale.
            models.CheckConstraint(
                condition=(
                    Q(kind="LOAD", delta_qty__gt=0, sale__isnull=True)
                    | Q(kind="SALE", delta_qty__lt=0, sale__isnull=False)
                    | Q(kind="SALE_REVERSAL", delta_qty__gt=0, sale__isnull=False)
                ),
                name="stockmove_sign_and_sale_by_kind",
            ),
            # Only one LOAD per van day.
            models.UniqueConstraint(
                fields=["day"],
                condition=Q(kind="LOAD"),
                name="stockmove_one_load_per_day",
            ),
            # A sale produces at most one SALE and one SALE_REVERSAL line.
            models.UniqueConstraint(
                fields=["sale", "kind"],
                condition=Q(sale__isnull=False),
                name="stockmove_one_per_sale_kind",
            ),
        ]
        indexes = [
            models.Index(
                fields=["day", "created_at"],
                name="stockmove_day_created_idx",
            ),
        ]

    def __str__(self):
        return f"#{self.seq} {self.kind} {self.delta_qty:+d}"


class CashMovement(models.Model):
    """
    One line of the van's cash ledger. Cash on hand is SUM(delta_cents).

    RECEIPT           +cents  cash received for a sale
    RECEIPT_REVERSAL  -cents  cash given back because a sale was reversed
    """

    class Kind(models.TextChoices):
        RECEIPT = "RECEIPT", "Receipt"
        RECEIPT_REVERSAL = "RECEIPT_REVERSAL", "Receipt reversal"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seq = models.BigIntegerField(
        unique=True,
        editable=False,
        db_default=next_value_from(CASH_MOVEMENT_SEQUENCE),
    )
    day = models.ForeignKey(
        VanDay, on_delete=models.PROTECT, related_name="cash_movements"
    )
    sale = models.ForeignKey(
        Sale, on_delete=models.PROTECT, related_name="cash_movements"
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    delta_cents = models.IntegerField()
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="cash_movements",
    )
    created_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(kind__in=["RECEIPT", "RECEIPT_REVERSAL"]),
                name="cashmove_kind_valid",
            ),
            # RECEIPT adds cash (positive), RECEIPT_REVERSAL removes it (negative).
            models.CheckConstraint(
                condition=(
                    Q(kind="RECEIPT", delta_cents__gt=0)
                    | Q(kind="RECEIPT_REVERSAL", delta_cents__lt=0)
                ),
                name="cashmove_sign_by_kind",
            ),
            # A sale has at most one receipt and one receipt reversal.
            models.UniqueConstraint(
                fields=["sale", "kind"], name="cashmove_one_per_sale_kind"
            ),
        ]
        indexes = [
            models.Index(fields=["day", "created_at"], name="cashmove_day_created_idx"),
        ]

    def __str__(self):
        return f"#{self.seq} {self.kind} {self.delta_cents:+d}"


class Correction(models.Model):
    """Links a reversed sale to the sale that replaces it, with a reason."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Each sale can be corrected once, and can be the replacement only once.
    original_sale = models.OneToOneField(
        Sale, on_delete=models.PROTECT, related_name="correction"
    )
    replacement_sale = models.OneToOneField(
        Sale, on_delete=models.PROTECT, related_name="replaces"
    )
    reason = models.CharField(max_length=500)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="corrections",
    )
    request_token = models.UUIDField(unique=True)
    request_fingerprint = models.CharField(max_length=64)
    created_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            # A sale cannot replace itself.
            models.CheckConstraint(
                condition=~Q(original_sale=F("replacement_sale")),
                name="correction_sales_distinct",
            ),
            models.CheckConstraint(
                condition=Q(reason__regex=NOT_BLANK),
                name="correction_reason_not_blank",
            ),
        ]

    def __str__(self):
        return f"Correction {self.original_sale_id} -> {self.replacement_sale_id}"


class Reconciliation(models.Model):
    """End-of-day count of stock and cash, compared with what the ledgers expect."""

    class Status(models.TextChoices):
        MATCHED = "MATCHED", "Matched"
        WITH_VARIANCE = "WITH_VARIANCE", "With variance"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # One reconciliation per van day.
    day = models.OneToOneField(
        VanDay, on_delete=models.PROTECT, related_name="reconciliation"
    )
    expected_qty = models.IntegerField()
    counted_qty = models.IntegerField()
    expected_cash_cents = models.IntegerField()
    counted_cash_cents = models.IntegerField()
    stock_variance = models.IntegerField()
    cash_variance_cents = models.IntegerField()
    status = models.CharField(max_length=16, choices=Status.choices)
    reason = models.CharField(max_length=500, null=True, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="reconciliations",
    )
    created_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=["MATCHED", "WITH_VARIANCE"]),
                name="recon_status_valid",
            ),
            # Counts and expectations can never be negative.
            models.CheckConstraint(
                condition=Q(
                    expected_qty__gte=0,
                    counted_qty__gte=0,
                    expected_cash_cents__gte=0,
                    counted_cash_cents__gte=0,
                ),
                name="recon_amounts_non_negative",
            ),
            # Variance is always "counted minus expected" (negative = missing).
            models.CheckConstraint(
                condition=Q(stock_variance=F("counted_qty") - F("expected_qty")),
                name="recon_stock_variance_matches",
            ),
            models.CheckConstraint(
                condition=Q(
                    cash_variance_cents=F("counted_cash_cents")
                    - F("expected_cash_cents")
                ),
                name="recon_cash_variance_matches",
            ),
            # MATCHED exactly when both variances are zero.
            models.CheckConstraint(
                condition=(
                    Q(status="MATCHED", stock_variance=0, cash_variance_cents=0)
                    | (
                        Q(status="WITH_VARIANCE")
                        & (~Q(stock_variance=0) | ~Q(cash_variance_cents=0))
                    )
                ),
                name="recon_status_matches_variance",
            ),
            # A variance must always be explained.
            models.CheckConstraint(
                condition=(
                    ~Q(status="WITH_VARIANCE")
                    | Q(reason__isnull=False, reason__regex=NOT_BLANK)
                ),
                name="recon_variance_needs_reason",
            ),
        ]

    def __str__(self):
        return f"Reconciliation {self.day_id} ({self.status})"
