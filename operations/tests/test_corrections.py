
import uuid
from unittest.mock import patch

from django.db import IntegrityError
from django.db.models import Sum
from django.test import TestCase
from django.utils import timezone

from operations.services import corrections, sales
from operations.services.errors import (
    ServiceConflict,
    ServicePermissionError,
    ServiceValidationError,
)

from routebook.models import (
    CashMovement,
    Correction,
    Customer,
    Payment,
    Reconciliation,
    Sale,
    StockMovement,
    VanDay,
)

from .test_sales import make_sales_world


class CorrectionsServiceTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        make_sales_world(cls)

        cls.replacement_customer = Customer.objects.create(
            code="CORRECTION-SHOP-02",
            display_name="Replacement shop",
        )

    def create_original_sale(self, quantity=4):
        """Create a real posted sale through the Sales service."""
        return sales.post_cash_sale(
            user=self.driver,
            day_id=self.day.pk,
            customer_id=self.customer.pk,
            quantity=quantity,
            cash_received_cents=quantity * 500,
            request_token=uuid.uuid4(),
        )[0]

    def correct(
        self,
        original_sale,
        quantity=2,
        cash=1000,
        reason="Wrong customer recorded",
        token=None,
        customer=None,
    ):
        return corrections.correct_sale(
            user=self.supervisor,
            original_sale_id=original_sale.pk,
            replacement_customer_id=(
                customer or self.replacement_customer
            ).pk,
            replacement_quantity=quantity,
            replacement_cash_received_cents=cash,
            reason=reason,
            request_token=token or uuid.uuid4(),
        )

    def test_supervisor_corrects_sale_successfully(self):
        original_sale = self.create_original_sale(quantity=4)

        correction, created = self.correct(original_sale)

        self.assertTrue(created)

        original_sale.refresh_from_db()
        replacement = correction.replacement_sale

        # Correction record
        self.assertEqual(correction.original_sale_id, original_sale.pk)
        self.assertEqual(correction.actor, self.supervisor)
        self.assertEqual(correction.reason, "Wrong customer recorded")

        # Original sale is reversed, not deleted.
        self.assertEqual(original_sale.status, Sale.Status.REVERSED)
        self.assertTrue(
            Sale.objects.filter(pk=original_sale.pk).exists()
        )

        # Replacement sale
        self.assertEqual(replacement.status, Sale.Status.POSTED)
        self.assertEqual(replacement.quantity, 2)
        self.assertEqual(replacement.unit_price_cents, 500)
        self.assertEqual(replacement.total_cents, 1000)
        self.assertEqual(
            replacement.customer,
            self.replacement_customer,
        )
        self.assertEqual(replacement.actor, self.supervisor)

        # Replacement sale uses the original recorded price.
        self.assertIsNone(replacement.request_token)
        self.assertIsNone(replacement.request_fingerprint)

        # Original payment is preserved.
        original_payment = Payment.objects.get(sale=original_sale)
        self.assertEqual(original_payment.amount_cents, 2000)
        self.assertEqual(original_payment.actor, self.driver)

        # Replacement payment is recorded by supervisor.
        replacement_payment = Payment.objects.get(
            sale=replacement
        )
        self.assertEqual(replacement_payment.amount_cents, 1000)
        self.assertEqual(
            replacement_payment.actor,
            self.supervisor,
        )

        # Original stock movement remains.
        original_stock = StockMovement.objects.get(
            sale=original_sale,
            kind=StockMovement.Kind.SALE,
        )
        self.assertEqual(original_stock.delta_qty, -4)

        # Stock reversal is appended.
        stock_reversal = StockMovement.objects.get(
            sale=original_sale,
            kind=StockMovement.Kind.SALE_REVERSAL,
        )
        self.assertEqual(stock_reversal.delta_qty, 4)
        self.assertEqual(stock_reversal.actor, self.supervisor)

        # Replacement stock movement.
        replacement_stock = StockMovement.objects.get(
            sale=replacement,
            kind=StockMovement.Kind.SALE,
        )
        self.assertEqual(replacement_stock.delta_qty, -2)

        # Original cash receipt remains.
        original_receipt = CashMovement.objects.get(
            sale=original_sale,
            kind=CashMovement.Kind.RECEIPT,
        )
        self.assertEqual(original_receipt.delta_cents, 2000)

        # Cash reversal is appended.
        cash_reversal = CashMovement.objects.get(
            sale=original_sale,
            kind=CashMovement.Kind.RECEIPT_REVERSAL,
        )
        self.assertEqual(cash_reversal.delta_cents, -2000)

        # Replacement cash receipt.
        replacement_receipt = CashMovement.objects.get(
            sale=replacement,
            kind=CashMovement.Kind.RECEIPT,
        )
        self.assertEqual(replacement_receipt.delta_cents, 1000)

        # Final balances:
        # Stock: 20 - 4 + 4 - 2 = 18
        # Cash: 2000 - 2000 + 1000 = 1000
        stock_total = self.day.stock_movements.aggregate(
            total=Sum("delta_qty")
        )["total"]

        cash_total = self.day.cash_movements.aggregate(
            total=Sum("delta_cents")
        )["total"]

        self.assertEqual(stock_total, 18)
        self.assertEqual(cash_total, 1000)

        self.assertEqual(Sale.objects.count(), 2)
        self.assertEqual(Payment.objects.count(), 2)
        self.assertEqual(Correction.objects.count(), 1)

    def test_driver_cannot_correct_a_sale(self):
        original_sale = self.create_original_sale()

        with self.assertRaises(ServicePermissionError):
            corrections.correct_sale(
                user=self.driver,
                original_sale_id=original_sale.pk,
                replacement_customer_id=self.customer.pk,
                replacement_quantity=2,
                replacement_cash_received_cents=1000,
                reason="Test correction",
                request_token=uuid.uuid4(),
            )

        original_sale.refresh_from_db()

        self.assertEqual(original_sale.status, Sale.Status.POSTED)
        self.assertEqual(Sale.objects.count(), 1)
        self.assertEqual(Correction.objects.count(), 0)

    def test_nonexistent_original_sale_is_rejected(self):
        with self.assertRaises(ServiceValidationError):
            corrections.correct_sale(
                user=self.supervisor,
                original_sale_id=uuid.uuid4(),
                replacement_customer_id=self.customer.pk,
                replacement_quantity=2,
                replacement_cash_received_cents=1000,
                reason="Test correction",
                request_token=uuid.uuid4(),
            )

        self.assertEqual(Correction.objects.count(), 0)

    def test_already_reversed_sale_cannot_be_corrected(self):
        original_sale = self.create_original_sale()

        Sale.objects.filter(pk=original_sale.pk).update(
            status=Sale.Status.REVERSED
        )

        with self.assertRaises(ServiceConflict):
            self.correct(original_sale)

        self.assertEqual(Correction.objects.count(), 0)

    def test_sale_cannot_be_corrected_twice(self):
        original_sale = self.create_original_sale()

        self.correct(original_sale)

        with self.assertRaises(ServiceConflict):
            self.correct(original_sale)

        self.assertEqual(Correction.objects.count(), 1)
        self.assertEqual(Sale.objects.count(), 2)

    def test_correction_is_rejected_for_closed_day(self):
        original_sale = self.create_original_sale()

        VanDay.objects.filter(pk=self.day.pk).update(
            status=VanDay.Status.CLOSED,
            closed_at=timezone.now(),
        )

        with self.assertRaises(ServiceConflict):
            self.correct(original_sale)

        self.assertEqual(Correction.objects.count(), 0)

        original_sale.refresh_from_db()
        self.assertEqual(original_sale.status, Sale.Status.POSTED)

    def test_correction_is_rejected_after_reconciliation(self):
        original_sale = self.create_original_sale()

        # Original sale: 4 units x 500 cents.
        # Expected stock = 16, expected cash = 2000.
        Reconciliation.objects.create(
            day=self.day,
            expected_qty=16,
            counted_qty=16,
            expected_cash_cents=2000,
            counted_cash_cents=2000,
            stock_variance=0,
            cash_variance_cents=0,
            status=Reconciliation.Status.MATCHED,
            actor=self.supervisor,
        )

        with self.assertRaises(ServiceConflict):
            self.correct(original_sale)

        self.assertEqual(Correction.objects.count(), 0)

        original_sale.refresh_from_db()
        self.assertEqual(original_sale.status, Sale.Status.POSTED)

    def test_insufficient_stock_for_replacement_is_rejected(self):
        original_sale = self.create_original_sale(quantity=4)

        # The reversal returns 4 units, so at most 20 are available.
        with self.assertRaises(ServiceConflict):
            self.correct(
                original_sale,
                quantity=21,
                cash=10500,
            )

        original_sale.refresh_from_db()

        self.assertEqual(original_sale.status, Sale.Status.POSTED)
        self.assertEqual(Correction.objects.count(), 0)
        self.assertEqual(Sale.objects.count(), 1)

        stock_total = self.day.stock_movements.aggregate(
            total=Sum("delta_qty")
        )["total"]

        self.assertEqual(stock_total, 16)

    def test_incorrect_replacement_cash_is_rejected(self):
        original_sale = self.create_original_sale()

        for cash in (999, 1001):
            with self.subTest(cash=cash):
                with self.assertRaises(ServiceValidationError):
                    self.correct(
                        original_sale,
                        quantity=2,
                        cash=cash,
                    )

        self.assertEqual(Correction.objects.count(), 0)
        self.assertEqual(Sale.objects.count(), 1)

    def test_inactive_replacement_customer_is_rejected(self):
        original_sale = self.create_original_sale()

        Customer.objects.filter(
            pk=self.replacement_customer.pk
        ).update(active=False)

        with self.assertRaises(ServiceValidationError):
            self.correct(original_sale)

        self.assertEqual(Correction.objects.count(), 0)
        self.assertEqual(Sale.objects.count(), 1)

    def test_invalid_quantities_are_rejected(self):
        original_sale = self.create_original_sale()

        for quantity in (0, -1, "2", 2.5, True, None):
            with self.subTest(quantity=quantity):
                with self.assertRaises(ServiceValidationError):
                    self.correct(
                        original_sale,
                        quantity=quantity,
                        cash=1000,
                    )

        self.assertEqual(Correction.objects.count(), 0)

    def test_invalid_cash_values_are_rejected(self):
        original_sale = self.create_original_sale()

        for cash in (0, -1, "1000", 1000.5, True, None):
            with self.subTest(cash=cash):
                with self.assertRaises(ServiceValidationError):
                    self.correct(
                        original_sale,
                        quantity=2,
                        cash=cash,
                    )

        self.assertEqual(Correction.objects.count(), 0)

    def test_blank_or_too_long_reason_is_rejected(self):
        original_sale = self.create_original_sale()

        for reason in ("", "   ", None, "x" * 501):
            with self.subTest(reason=reason):
                with self.assertRaises(ServiceValidationError):
                    self.correct(
                        original_sale,
                        reason=reason,
                    )

        self.assertEqual(Correction.objects.count(), 0)

    def test_invalid_request_token_is_rejected(self):
        original_sale = self.create_original_sale()

        with self.assertRaises(ServiceValidationError):
            corrections.correct_sale(
                user=self.supervisor,
                original_sale_id=original_sale.pk,
                replacement_customer_id=self.customer.pk,
                replacement_quantity=2,
                replacement_cash_received_cents=1000,
                reason="Test correction",
                request_token="not-a-uuid",
            )

        self.assertEqual(Correction.objects.count(), 0)

    def test_repeated_request_returns_existing_correction(self):
        original_sale = self.create_original_sale()
        token = uuid.uuid4()

        first, first_created = self.correct(
            original_sale,
            token=token,
        )

        second, second_created = self.correct(
            original_sale,
            token=token,
        )

        self.assertTrue(first_created)
        self.assertFalse(second_created)
        self.assertEqual(first.pk, second.pk)

        self.assertEqual(Correction.objects.count(), 1)
        self.assertEqual(Sale.objects.count(), 2)
        self.assertEqual(Payment.objects.count(), 2)

    def test_reusing_token_with_different_data_is_rejected(self):
        original_sale = self.create_original_sale()
        token = uuid.uuid4()

        self.correct(
            original_sale,
            token=token,
        )

        with self.assertRaises(ServiceConflict):
            self.correct(
                original_sale,
                quantity=3,
                cash=1500,
                token=token,
            )

        self.assertEqual(Correction.objects.count(), 1)
        self.assertEqual(Sale.objects.count(), 2)

    def test_correction_rolls_back_if_replacement_receipt_fails(self):
        original_sale = self.create_original_sale()

        original_create = CashMovement.objects.create

        def fail_on_replacement_receipt(**kwargs):
            if kwargs.get("kind") == CashMovement.Kind.RECEIPT:
                raise IntegrityError("Simulated database failure")

            return original_create(**kwargs)

        with patch(
            "operations.services.corrections.CashMovement.objects.create",
            side_effect=fail_on_replacement_receipt,
        ):
            with self.assertRaises(IntegrityError):
                self.correct(original_sale)

        # Original sale must remain posted.
        original_sale.refresh_from_db()
        self.assertEqual(original_sale.status, Sale.Status.POSTED)

        # No correction or replacement sale may remain.
        self.assertEqual(Correction.objects.count(), 0)
        self.assertEqual(Sale.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 1)

        # Original ledgers must remain unchanged.
        self.assertEqual(
            StockMovement.objects.filter(day=self.day).count(),
            2,
        )
        self.assertEqual(
            CashMovement.objects.filter(day=self.day).count(),
            1,
        )

        stock_total = self.day.stock_movements.aggregate(
            total=Sum("delta_qty")
        )["total"]

        cash_total = self.day.cash_movements.aggregate(
            total=Sum("delta_cents")
        )["total"]

        self.assertEqual(stock_total, 16)
        self.assertEqual(cash_total, 2000)
