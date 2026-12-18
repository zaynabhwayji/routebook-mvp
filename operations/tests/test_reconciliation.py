import uuid
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import Sum
from django.test import TestCase

from operations.services import reconciliation, sales
from operations.services.errors import (
    ServiceConflict,
    ServicePermissionError,
    ServiceValidationError,
)
from operations.tests.test_sales import make_sales_world

from routebook.models import (
    CashMovement,
    Reconciliation,
    StockMovement,
    VanDay,
)


class CloseDayTests(TestCase):
    def setUp(self):
        # The helper assigns objects directly to self.
        make_sales_world(self)

        self.day.refresh_from_db()
        self.supervisor.refresh_from_db()
        self.driver.refresh_from_db()

        # Create a real cash sale: 1 unit × 500 cents.
        sales.post_cash_sale(
            user=self.driver,
            day_id=self.day.pk,
            customer_id=self.customer.pk,
            quantity=1,
            cash_received_cents=500,
            request_token=uuid.uuid4(),
        )

        self.day.refresh_from_db()

    def expected_stock(self):
        return (
            StockMovement.objects.filter(day=self.day)
            .aggregate(total=Sum("delta_qty"))["total"]
            or 0
        )

    def expected_cash(self):
        return (
            CashMovement.objects.filter(day=self.day)
            .aggregate(total=Sum("delta_cents"))["total"]
            or 0
        )

    def close_with_expected_counts(self, **kwargs):
        return reconciliation.close_day(
            user=self.supervisor,
            day_id=self.day.pk,
            counted_qty=self.expected_stock(),
            counted_cash_cents=self.expected_cash(),
            **kwargs,
        )

    # --------------------------------------------------
    # Successful reconciliation
    # --------------------------------------------------

    def test_close_day_without_variance(self):
        expected_qty = self.expected_stock()
        expected_cash = self.expected_cash()

        result, created = reconciliation.close_day(
            user=self.supervisor,
            day_id=self.day.pk,
            counted_qty=expected_qty,
            counted_cash_cents=expected_cash,
        )

        self.assertTrue(created)

        self.assertEqual(result.expected_qty, expected_qty)
        self.assertEqual(result.counted_qty, expected_qty)

        self.assertEqual(result.expected_cash_cents, expected_cash)
        self.assertEqual(result.counted_cash_cents, expected_cash)

        self.assertEqual(result.stock_variance, 0)
        self.assertEqual(result.cash_variance_cents, 0)
        self.assertEqual(result.status, "MATCHED")
        self.assertEqual(result.reason, "")

        self.day.refresh_from_db()

        self.assertEqual(self.day.status, VanDay.Status.CLOSED)
        self.assertIsNotNone(self.day.closed_at)

    def test_close_day_with_stock_and_cash_variance(self):
        expected_qty = self.expected_stock()
        expected_cash = self.expected_cash()

        result, created = reconciliation.close_day(
            user=self.supervisor,
            day_id=self.day.pk,
            counted_qty=expected_qty - 1,
            counted_cash_cents=expected_cash - 500,
            reason="Physical count/cash shortage under review",
        )

        self.assertTrue(created)

        self.assertEqual(result.stock_variance, -1)
        self.assertEqual(result.cash_variance_cents, -500)
        self.assertEqual(result.status, "WITH_VARIANCE")
        self.assertEqual(
            result.reason,
            "Physical count/cash shortage under review",
        )

        self.day.refresh_from_db()
        self.assertEqual(self.day.status, VanDay.Status.CLOSED)

    def test_close_day_with_stock_variance_only(self):
        result, created = reconciliation.close_day(
            user=self.supervisor,
            day_id=self.day.pk,
            counted_qty=self.expected_stock() - 1,
            counted_cash_cents=self.expected_cash(),
            reason="One unit missing",
        )

        self.assertTrue(created)
        self.assertEqual(result.stock_variance, -1)
        self.assertEqual(result.cash_variance_cents, 0)
        self.assertEqual(result.status, "WITH_VARIANCE")

    def test_close_day_with_cash_variance_only(self):
        result, created = reconciliation.close_day(
            user=self.supervisor,
            day_id=self.day.pk,
            counted_qty=self.expected_stock(),
            counted_cash_cents=self.expected_cash() - 500,
            reason="Cash shortage",
        )

        self.assertTrue(created)
        self.assertEqual(result.stock_variance, 0)
        self.assertEqual(result.cash_variance_cents, -500)
        self.assertEqual(result.status, "WITH_VARIANCE")

    # --------------------------------------------------
    # Validation
    # --------------------------------------------------

    def test_variance_without_reason_is_rejected(self):
        with self.assertRaises(ServiceValidationError):
            reconciliation.close_day(
                user=self.supervisor,
                day_id=self.day.pk,
                counted_qty=self.expected_stock() - 1,
                counted_cash_cents=self.expected_cash(),
            )

        self.day.refresh_from_db()

        self.assertEqual(self.day.status, VanDay.Status.ACTIVE)
        self.assertIsNone(self.day.closed_at)
        self.assertFalse(
            Reconciliation.objects.filter(day=self.day).exists()
        )

    def test_negative_counted_quantity_is_rejected(self):
        with self.assertRaises(ServiceValidationError):
            reconciliation.close_day(
                user=self.supervisor,
                day_id=self.day.pk,
                counted_qty=-1,
                counted_cash_cents=self.expected_cash(),
            )

    def test_negative_counted_cash_is_rejected(self):
        with self.assertRaises(ServiceValidationError):
            reconciliation.close_day(
                user=self.supervisor,
                day_id=self.day.pk,
                counted_qty=self.expected_stock(),
                counted_cash_cents=-1,
            )

    def test_non_integer_counted_quantity_is_rejected(self):
        with self.assertRaises(ServiceValidationError):
            reconciliation.close_day(
                user=self.supervisor,
                day_id=self.day.pk,
                counted_qty=Decimal("10.5"),
                counted_cash_cents=self.expected_cash(),
            )

    def test_non_integer_counted_cash_is_rejected(self):
        with self.assertRaises(ServiceValidationError):
            reconciliation.close_day(
                user=self.supervisor,
                day_id=self.day.pk,
                counted_qty=self.expected_stock(),
                counted_cash_cents=Decimal("100.5"),
            )

    def test_boolean_count_is_rejected(self):
        with self.assertRaises(ServiceValidationError):
            reconciliation.close_day(
                user=self.supervisor,
                day_id=self.day.pk,
                counted_qty=True,
                counted_cash_cents=self.expected_cash(),
            )

    def test_boolean_cash_is_rejected(self):
        with self.assertRaises(ServiceValidationError):
            reconciliation.close_day(
                user=self.supervisor,
                day_id=self.day.pk,
                counted_qty=self.expected_stock(),
                counted_cash_cents=True,
            )

    def test_reason_must_be_a_string(self):
        with self.assertRaises(ServiceValidationError):
            reconciliation.close_day(
                user=self.supervisor,
                day_id=self.day.pk,
                counted_qty=self.expected_stock() - 1,
                counted_cash_cents=self.expected_cash(),
                reason=123,
            )

    def test_reason_too_long_is_rejected(self):
        with self.assertRaises(ServiceValidationError):
            reconciliation.close_day(
                user=self.supervisor,
                day_id=self.day.pk,
                counted_qty=self.expected_stock(),
                counted_cash_cents=self.expected_cash(),
                reason="x" * 501,
            )

    # --------------------------------------------------
    # Permissions
    # --------------------------------------------------

    def test_driver_cannot_close_day(self):
        with self.assertRaises(ServicePermissionError):
            reconciliation.close_day(
                user=self.driver,
                day_id=self.day.pk,
                counted_qty=self.expected_stock(),
                counted_cash_cents=self.expected_cash(),
            )

        self.day.refresh_from_db()
        self.assertEqual(self.day.status, VanDay.Status.ACTIVE)

    def test_unauthenticated_user_cannot_close_day(self):
        user_model = get_user_model()
        anonymous_user = user_model()

        with self.assertRaises(ServicePermissionError):
            reconciliation.close_day(
                user=anonymous_user,
                day_id=self.day.pk,
                counted_qty=self.expected_stock(),
                counted_cash_cents=self.expected_cash(),
            )

    # --------------------------------------------------
    # Day state and duplicate protection
    # --------------------------------------------------

    def test_closed_day_cannot_be_reconciled_again(self):
        reconciliation.close_day(
            user=self.supervisor,
            day_id=self.day.pk,
            counted_qty=self.expected_stock(),
            counted_cash_cents=self.expected_cash(),
        )

        with self.assertRaises(ServiceConflict):
            reconciliation.close_day(
                user=self.supervisor,
                day_id=self.day.pk,
                counted_qty=20,
                counted_cash_cents=0,
            )

        self.assertEqual(
            Reconciliation.objects.filter(day=self.day).count(),
            1,
        )

    def test_created_day_cannot_be_reconciled(self):
        VanDay.objects.filter(pk=self.day.pk).update(
            status=VanDay.Status.CREATED,
            activated_at=None,
        )

        with self.assertRaises(ServiceConflict):
            reconciliation.close_day(
                user=self.supervisor,
                day_id=self.day.pk,
                counted_qty=self.expected_stock(),
                counted_cash_cents=self.expected_cash(),
            )

        self.assertFalse(
            Reconciliation.objects.filter(day=self.day).exists()
        )

    def test_missing_day_is_rejected(self):
        with self.assertRaises(ServiceValidationError):
            reconciliation.close_day(
                user=self.supervisor,
                day_id="00000000-0000-0000-0000-000000000000",
                counted_qty=0,
                counted_cash_cents=0,
            )

    # --------------------------------------------------
    # Ledger integrity
    # --------------------------------------------------

    def test_reconciliation_does_not_change_ledgers(self):
        stock_before = list(
            StockMovement.objects.filter(day=self.day)
            .order_by("seq")
            .values_list("kind", "delta_qty")
        )

        cash_before = list(
            CashMovement.objects.filter(day=self.day)
            .order_by("seq")
            .values_list("kind", "delta_cents")
        )

        reconciliation.close_day(
            user=self.supervisor,
            day_id=self.day.pk,
            counted_qty=self.expected_stock() - 1,
            counted_cash_cents=self.expected_cash() - 500,
            reason="Variance recorded",
        )

        stock_after = list(
            StockMovement.objects.filter(day=self.day)
            .order_by("seq")
            .values_list("kind", "delta_qty")
        )

        cash_after = list(
            CashMovement.objects.filter(day=self.day)
            .order_by("seq")
            .values_list("kind", "delta_cents")
        )

        self.assertEqual(stock_before, stock_after)
        self.assertEqual(cash_before, cash_after)

    def test_failed_reconciliation_does_not_close_day(self):
        with self.assertRaises(ServiceValidationError):
            reconciliation.close_day(
                user=self.supervisor,
                day_id=self.day.pk,
                counted_qty=self.expected_stock() - 1,
                counted_cash_cents=self.expected_cash(),
                reason="",
            )

        self.day.refresh_from_db()

        self.assertEqual(self.day.status, VanDay.Status.ACTIVE)
        self.assertIsNone(self.day.closed_at)
        self.assertFalse(
            Reconciliation.objects.filter(day=self.day).exists()
        )
