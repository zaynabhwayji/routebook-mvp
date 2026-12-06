"""
RB-6: one test per key database rule.

Each test writes a bad row straight to PostgreSQL with .create()/.update()
(which skip Django validation) and expects the DATABASE to reject it with
IntegrityError. Each bad write is wrapped in transaction.atomic() so the
failed statement does not break the rest of the test.
"""

import datetime
import uuid

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from routebook.models import (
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

FINGERPRINT = "a" * 64


class RouteBookTestData(TestCase):
    """Shared fixture: one van, product, customer, driver and an ACTIVE day."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.driver = User.objects.create_user("driver_t")
        cls.supervisor = User.objects.create_user("supervisor_t")
        cls.van = Van.objects.create(code="VAN-T1")
        cls.product = Product.objects.create(
            sku="SKU-T1", name="Test carton", unit_price_cents=500
        )
        cls.customer = Customer.objects.create(code="C-T1", display_name="Test shop")
        cls.day = VanDay.objects.create(
            van=cls.van,
            product=cls.product,
            driver=cls.driver,
            opened_by=cls.supervisor,
            day_date=datetime.date(2026, 12, 1),
            status=VanDay.Status.ACTIVE,
            activated_at=timezone.now(),
        )

    def make_sale(self, **overrides):
        values = dict(
            day=self.day,
            customer=self.customer,
            product=self.product,
            quantity=2,
            unit_price_cents=500,
            total_cents=1000,
            request_token=uuid.uuid4(),
            request_fingerprint=FINGERPRINT,
            actor=self.driver,
        )
        values.update(overrides)
        return Sale.objects.create(**values)

    def assertRejected(self, func):
        """The database must refuse the write."""
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                func()


class MasterDataTests(RouteBookTestData):
    def test_product_price_must_be_positive(self):
        self.assertRejected(
            lambda: Product.objects.create(sku="SKU-0", name="Free", unit_price_cents=0)
        )

    def test_product_name_cannot_be_blank(self):
        self.assertRejected(
            lambda: Product.objects.create(sku="SKU-B", name="   ", unit_price_cents=1)
        )

    def test_van_code_is_unique(self):
        self.assertRejected(lambda: Van.objects.create(code="VAN-T1"))

    def test_created_at_is_filled_by_database(self):
        self.assertIsNotNone(self.van.created_at)


class VanDayTests(RouteBookTestData):
    def test_status_must_be_known(self):
        self.assertRejected(
            lambda: VanDay.objects.filter(pk=self.day.pk).update(status="OPEN")
        )

    def test_one_day_per_van_and_date(self):
        # Close the existing day so only the (van, day_date) rule can fail.
        VanDay.objects.filter(pk=self.day.pk).update(
            status=VanDay.Status.CLOSED, closed_at=timezone.now()
        )
        self.assertRejected(
            lambda: VanDay.objects.create(
                van=self.van,
                product=self.product,
                driver=self.driver,
                opened_by=self.supervisor,
                day_date=self.day.day_date,
                status=VanDay.Status.CLOSED,
                closed_at=timezone.now(),
            )
        )

    def test_only_one_open_day_per_van(self):
        self.assertRejected(
            lambda: VanDay.objects.create(
                van=self.van,
                product=self.product,
                driver=self.driver,
                opened_by=self.supervisor,
                day_date=datetime.date(2026, 12, 2),
            )
        )

    def test_closed_day_needs_closed_at(self):
        self.assertRejected(
            lambda: VanDay.objects.filter(pk=self.day.pk).update(
                status=VanDay.Status.CLOSED
            )
        )

    def test_open_day_cannot_have_closed_at(self):
        self.assertRejected(
            lambda: VanDay.objects.filter(pk=self.day.pk).update(
                closed_at=timezone.now()
            )
        )


class SaleTests(RouteBookTestData):
    def test_total_must_equal_quantity_times_price(self):
        self.assertRejected(lambda: self.make_sale(total_cents=999))

    def test_quantity_must_be_positive(self):
        self.assertRejected(lambda: self.make_sale(quantity=0, total_cents=0))

    def test_token_and_fingerprint_come_together(self):
        self.assertRejected(lambda: self.make_sale(request_fingerprint=None))

    def test_replacement_sale_may_have_no_token(self):
        sale = self.make_sale(request_token=None, request_fingerprint=None)
        self.assertIsNone(sale.request_token)

    def test_request_token_is_unique(self):
        token = uuid.uuid4()
        self.make_sale(request_token=token)
        self.assertRejected(lambda: self.make_sale(request_token=token))

    def test_status_posted_to_reversed_is_allowed(self):
        sale = self.make_sale()
        Sale.objects.filter(pk=sale.pk).update(status=Sale.Status.REVERSED)
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.Status.REVERSED)

    def test_save_with_only_status_change_is_allowed(self):
        sale = self.make_sale()
        sale.status = Sale.Status.REVERSED
        sale.save()  # Django rewrites every column, but only status differs.

    def test_quantity_change_is_rejected(self):
        sale = self.make_sale()
        self.assertRejected(
            lambda: Sale.objects.filter(pk=sale.pk).update(
                quantity=3, total_cents=1500
            )
        )

    def test_status_change_plus_other_change_is_rejected(self):
        sale = self.make_sale()
        self.assertRejected(
            lambda: Sale.objects.filter(pk=sale.pk).update(
                status=Sale.Status.REVERSED, customer=self.customer, quantity=1,
                total_cents=500,
            )
        )

    def test_reversed_back_to_posted_is_rejected(self):
        sale = self.make_sale()
        Sale.objects.filter(pk=sale.pk).update(status=Sale.Status.REVERSED)
        self.assertRejected(
            lambda: Sale.objects.filter(pk=sale.pk).update(status=Sale.Status.POSTED)
        )

    def test_sale_delete_is_rejected(self):
        sale = self.make_sale()
        self.assertRejected(lambda: Sale.objects.filter(pk=sale.pk).delete())


class StockMovementTests(RouteBookTestData):
    def load(self, qty=10):
        return StockMovement.objects.create(
            day=self.day,
            kind=StockMovement.Kind.LOAD,
            delta_qty=qty,
            actor=self.supervisor,
        )

    def test_seq_is_filled_and_increasing(self):
        first = self.load()
        sale = self.make_sale()
        second = StockMovement.objects.create(
            day=self.day,
            sale=sale,
            kind=StockMovement.Kind.SALE,
            delta_qty=-2,
            actor=self.driver,
        )
        self.assertIsNotNone(first.seq)
        self.assertGreater(second.seq, first.seq)

    def test_load_must_be_positive(self):
        self.assertRejected(lambda: self.load(qty=-5))

    def test_sale_movement_must_be_negative(self):
        sale = self.make_sale()
        self.assertRejected(
            lambda: StockMovement.objects.create(
                day=self.day,
                sale=sale,
                kind=StockMovement.Kind.SALE,
                delta_qty=2,
                actor=self.driver,
            )
        )

    def test_sale_movement_needs_a_sale(self):
        self.assertRejected(
            lambda: StockMovement.objects.create(
                day=self.day,
                kind=StockMovement.Kind.SALE,
                delta_qty=-2,
                actor=self.driver,
            )
        )

    def test_second_load_for_same_day_is_rejected(self):
        self.load()
        self.assertRejected(lambda: self.load())

    def test_one_movement_per_sale_and_kind(self):
        sale = self.make_sale()

        def sale_line():
            return StockMovement.objects.create(
                day=self.day,
                sale=sale,
                kind=StockMovement.Kind.SALE,
                delta_qty=-2,
                actor=self.driver,
            )

        sale_line()
        self.assertRejected(sale_line)

    def test_update_is_rejected(self):
        move = self.load()
        self.assertRejected(
            lambda: StockMovement.objects.filter(pk=move.pk).update(delta_qty=99)
        )

    def test_delete_is_rejected(self):
        move = self.load()
        self.assertRejected(lambda: StockMovement.objects.filter(pk=move.pk).delete())


class CashMovementTests(RouteBookTestData):
    def test_receipt_must_be_positive(self):
        sale = self.make_sale()
        self.assertRejected(
            lambda: CashMovement.objects.create(
                day=self.day,
                sale=sale,
                kind=CashMovement.Kind.RECEIPT,
                delta_cents=-1000,
                actor=self.driver,
            )
        )

    def test_reversal_must_be_negative(self):
        sale = self.make_sale()
        self.assertRejected(
            lambda: CashMovement.objects.create(
                day=self.day,
                sale=sale,
                kind=CashMovement.Kind.RECEIPT_REVERSAL,
                delta_cents=1000,
                actor=self.driver,
            )
        )

    def test_one_receipt_per_sale(self):
        sale = self.make_sale()

        def receipt():
            return CashMovement.objects.create(
                day=self.day,
                sale=sale,
                kind=CashMovement.Kind.RECEIPT,
                delta_cents=1000,
                actor=self.driver,
            )

        receipt()
        self.assertRejected(receipt)

    def test_delete_is_rejected(self):
        sale = self.make_sale()
        move = CashMovement.objects.create(
            day=self.day,
            sale=sale,
            kind=CashMovement.Kind.RECEIPT,
            delta_cents=1000,
            actor=self.driver,
        )
        self.assertRejected(lambda: CashMovement.objects.filter(pk=move.pk).delete())


class PaymentTests(RouteBookTestData):
    def test_amount_must_be_positive(self):
        sale = self.make_sale()
        self.assertRejected(
            lambda: Payment.objects.create(sale=sale, amount_cents=0, actor=self.driver)
        )

    def test_method_must_be_cash(self):
        sale = self.make_sale()
        self.assertRejected(
            lambda: Payment.objects.create(sale=sale, amount_cents=1000, actor=self.driver, method="CARD")
        )

    def test_one_payment_per_sale(self):
        sale = self.make_sale()
        Payment.objects.create(sale=sale, amount_cents=1000, actor=self.driver)
        self.assertRejected(lambda: Payment.objects.create(sale=sale, amount_cents=1000, actor=self.driver))

    def test_actor_is_required(self):
        sale = self.make_sale()
        self.assertRejected(
            lambda: Payment.objects.create(sale=sale, amount_cents=1000, actor=None)
        )

    def test_update_is_rejected(self):
        payment = Payment.objects.create(sale=self.make_sale(), amount_cents=1000, actor=self.driver)
        self.assertRejected(
            lambda: Payment.objects.filter(pk=payment.pk).update(amount_cents=1)
        )


class CorrectionTests(RouteBookTestData):
    def make_correction(self, original, replacement, reason="Wrong quantity"):
        return Correction.objects.create(
            original_sale=original,
            replacement_sale=replacement,
            reason=reason,
            actor=self.supervisor,
            request_token=uuid.uuid4(),
            request_fingerprint=FINGERPRINT,
        )

    def test_sale_cannot_replace_itself(self):
        sale = self.make_sale()
        self.assertRejected(lambda: self.make_correction(sale, sale))

    def test_reason_cannot_be_blank(self):
        original = self.make_sale()
        replacement = self.make_sale(request_token=None, request_fingerprint=None)
        self.assertRejected(lambda: self.make_correction(original, replacement, "  "))

    def test_sale_is_corrected_only_once(self):
        original = self.make_sale()
        first = self.make_sale(request_token=None, request_fingerprint=None)
        second = self.make_sale(request_token=None, request_fingerprint=None)
        self.make_correction(original, first)
        self.assertRejected(lambda: self.make_correction(original, second))

    def test_delete_is_rejected(self):
        original = self.make_sale()
        replacement = self.make_sale(request_token=None, request_fingerprint=None)
        correction = self.make_correction(original, replacement)
        self.assertRejected(
            lambda: Correction.objects.filter(pk=correction.pk).delete()
        )


class ReconciliationTests(RouteBookTestData):
    def make_recon(self, **overrides):
        values = dict(
            day=self.day,
            expected_qty=8,
            counted_qty=8,
            expected_cash_cents=1000,
            counted_cash_cents=1000,
            stock_variance=0,
            cash_variance_cents=0,
            status=Reconciliation.Status.MATCHED,
            actor=self.supervisor,
        )
        values.update(overrides)
        return Reconciliation.objects.create(**values)

    def test_matched_reconciliation_is_accepted(self):
        self.assertEqual(self.make_recon().status, Reconciliation.Status.MATCHED)

    def test_variance_must_equal_counted_minus_expected(self):
        self.assertRejected(
            lambda: self.make_recon(
                counted_qty=7,
                stock_variance=1,  # should be 7 - 8 = -1
                status=Reconciliation.Status.WITH_VARIANCE,
                reason="One carton missing",
            )
        )

    def test_matched_requires_zero_variances(self):
        self.assertRejected(
            lambda: self.make_recon(counted_cash_cents=900, cash_variance_cents=-100)
        )

    def test_with_variance_requires_a_variance(self):
        self.assertRejected(
            lambda: self.make_recon(
                status=Reconciliation.Status.WITH_VARIANCE, reason="Nothing wrong"
            )
        )

    def test_with_variance_requires_a_reason(self):
        self.assertRejected(
            lambda: self.make_recon(
                counted_qty=7,
                stock_variance=-1,
                status=Reconciliation.Status.WITH_VARIANCE,
                reason=None,
            )
        )

    def test_counts_cannot_be_negative(self):
        self.assertRejected(
            lambda: self.make_recon(
                counted_qty=-1,
                stock_variance=-9,
                status=Reconciliation.Status.WITH_VARIANCE,
                reason="Bad count",
            )
        )

    def test_one_reconciliation_per_day(self):
        self.make_recon()
        self.assertRejected(lambda: self.make_recon())

    def test_update_is_rejected(self):
        recon = self.make_recon()
        self.assertRejected(
            lambda: Reconciliation.objects.filter(pk=recon.pk).update(reason="edited")
        )
