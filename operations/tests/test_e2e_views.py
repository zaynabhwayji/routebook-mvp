"""
End-to-end and view-level tests for R1-R4 through real HTTP requests.

E2E-01 (PRD §6, TDD T-08): load 20 -> wrong sale 6/$30 -> audited correction
to 5/$25 -> count 14/$20 -> close WITH_VARIANCE, then abuse checks.
The other classes cover TDD T-05, T-06, T-07, T-09 and T-10 at the view level.
"""

import threading
import uuid

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.db.models import Sum
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from operations.services.errors import ServiceConflict
from operations.services.sales import post_cash_sale
from operations.templatetags.routebook_format import (
    signed,
    signed_usd,
    usd,
    variance_label,
)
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

PASSWORD = "pw-e2e-Route-123"


def make_pilot(test):
    """The PRD §6 test data: one van, DAIRY-01 at $5, SHOP-01, one supervisor and driver."""
    User = get_user_model()
    test.supervisor = User.objects.create_user("supervisor_e2e", password=PASSWORD)
    test.supervisor.groups.add(Group.objects.get_or_create(name="Supervisor")[0])
    test.driver = User.objects.create_user("driver_e2e", password=PASSWORD)
    test.driver.groups.add(Group.objects.get_or_create(name="Driver")[0])
    test.other_driver = User.objects.create_user("driver_other", password=PASSWORD)
    test.other_driver.groups.add(Group.objects.get_or_create(name="Driver")[0])
    test.van = Van.objects.create(code="VAN-E2E")
    test.product = Product.objects.create(
        sku="DAIRY-E2E", name="Dairy carton", unit_price_cents=500
    )
    test.customer = Customer.objects.create(code="SHOP-E2E", display_name="Test shop")


def stock_sum(day):
    return StockMovement.objects.filter(day=day).aggregate(t=Sum("delta_qty"))["t"] or 0


def cash_sum(day):
    return CashMovement.objects.filter(day=day).aggregate(t=Sum("delta_cents"))["t"] or 0


def row_counts():
    return (
        Sale.objects.count(),
        Payment.objects.count(),
        StockMovement.objects.count(),
        CashMovement.objects.count(),
        Correction.objects.count(),
        Reconciliation.objects.count(),
    )


class PilotMixin:
    def login(self, user):
        self.client.logout()
        self.assertTrue(self.client.login(username=user.username, password=PASSWORD))

    def open_and_load(self, quantity=20):
        self.login(self.supervisor)
        response = self.client.post(
            reverse("day_new"),
            {"van": self.van.pk, "driver": self.driver.pk, "product": self.product.pk},
        )
        self.assertEqual(response.status_code, 303)
        day = VanDay.objects.get(van=self.van)
        response = self.client.post(reverse("day_load", args=[day.pk]), {"quantity": quantity})
        self.assertEqual(response.status_code, 303)
        day.refresh_from_db()
        return day

    def sell(self, day, quantity, cash, token=None):
        return self.client.post(
            reverse("sale_create", args=[day.pk]),
            {
                "customer": self.customer.pk,
                "quantity": quantity,
                "cash_received": cash,
                "request_token": str(token or uuid.uuid4()),
            },
        )

    def correct(self, day, sale, quantity, cash, reason, token=None):
        return self.client.post(
            reverse("sale_correct_one", args=[day.pk, sale.pk]),
            {
                "replacement_customer": self.customer.pk,
                "replacement_quantity": quantity,
                "replacement_cash_received": cash,
                "reason": reason,
                "request_token": str(token or uuid.uuid4()),
            },
        )

    def reconcile(self, day, qty, cash, reason=""):
        return self.client.post(
            reverse("day_reconcile", args=[day.pk]),
            {"counted_qty": qty, "counted_cash": cash, "reason": reason},
        )


class E2E01AcceptanceTest(PilotMixin, TestCase):
    """PRD §6 E2E-01, step by step, through the same URLs the browser uses."""

    def setUp(self):
        make_pilot(self)

    def test_e2e_01_load_wrong_sale_correction_reconciliation(self):
        # Step 1: supervisor opens the day and loads 20 units.
        day = self.open_and_load(20)
        self.assertEqual(day.status, VanDay.Status.ACTIVE)
        self.assertEqual((stock_sum(day), cash_sum(day)), (20, 0))
        page = self.client.get(reverse("day_detail", args=[day.pk]))
        self.assertContains(page, "20 units")
        self.assertContains(page, "$0.00")

        # Step 2: the assigned driver sells 6 units for $30 cash.
        self.login(self.driver)
        self.assertRedirects(self.client.get(reverse("home")), reverse("day_detail", args=[day.pk]))
        sale_token = uuid.uuid4()
        response = self.sell(day, 6, "30.00", token=sale_token)
        self.assertEqual(response.status_code, 303)
        self.assertEqual((stock_sum(day), cash_sum(day)), (14, 3000))
        wrong_sale = Sale.objects.get(day=day)
        page = self.client.get(reverse("day_detail", args=[day.pk]))
        self.assertContains(page, "14 units")
        self.assertContains(page, "$30.00")

        # Step 3: the supervisor replaces it with 5 units / $25 and a reason.
        self.login(self.supervisor)
        form_page = self.client.get(reverse("sale_correct_one", args=[day.pk, wrong_sale.pk]))
        self.assertEqual(form_page.status_code, 200)
        self.assertContains(form_page, "Reverse and replace sale")
        response = self.correct(day, wrong_sale, 5, "25.00", "Quantity entered incorrectly")
        self.assertEqual(response.status_code, 303)

        wrong_sale.refresh_from_db()
        self.assertEqual(wrong_sale.status, Sale.Status.REVERSED)
        correction = Correction.objects.get(original_sale=wrong_sale)
        replacement = correction.replacement_sale
        self.assertEqual(
            (replacement.quantity, replacement.total_cents, replacement.status),
            (5, 2500, Sale.Status.POSTED),
        )
        self.assertEqual(correction.reason, "Quantity entered incorrectly")
        self.assertEqual(correction.actor, self.supervisor)
        self.assertIsNotNone(correction.created_at)

        stock_deltas = list(
            StockMovement.objects.filter(day=day).order_by("seq").values_list("delta_qty", flat=True)
        )
        cash_deltas = list(
            CashMovement.objects.filter(day=day).order_by("seq").values_list("delta_cents", flat=True)
        )
        self.assertEqual(stock_deltas, [20, -6, 6, -5])
        self.assertEqual(cash_deltas, [3000, -3000, 2500])
        self.assertEqual((stock_sum(day), cash_sum(day)), (15, 2500))

        audit = self.client.get(reverse("day_audit", args=[day.pk]))
        self.assertEqual(audit.status_code, 200)
        self.assertContains(audit, "Quantity entered incorrectly")
        self.assertContains(audit, "Sale reversal")
        self.assertContains(audit, "Receipt reversal")
        self.assertContains(audit, "supervisor_e2e")

        # Step 4a: counts 14 / $20 without a reason are refused; nothing closes.
        before = row_counts()
        response = self.reconcile(day, 14, "20.00", "")
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "A reason is required", status_code=400)
        day.refresh_from_db()
        self.assertEqual(day.status, VanDay.Status.ACTIVE)
        self.assertEqual(row_counts(), before)

        # Step 4b: with a reason the day closes WITH_VARIANCE (-1 unit, -$5).
        response = self.reconcile(day, 14, "20.00", "Physical count/cash shortage under review")
        self.assertEqual(response.status_code, 303)
        day.refresh_from_db()
        self.assertEqual(day.status, VanDay.Status.CLOSED)
        rec = Reconciliation.objects.get(day=day)
        self.assertEqual(
            (rec.expected_qty, rec.expected_cash_cents, rec.counted_qty, rec.counted_cash_cents),
            (15, 2500, 14, 2000),
        )
        self.assertEqual((rec.stock_variance, rec.cash_variance_cents), (-1, -500))
        self.assertEqual(rec.status, Reconciliation.Status.WITH_VARIANCE)
        # The count never rewrites the expected ledger.
        self.assertEqual((stock_sum(day), cash_sum(day)), (15, 2500))

        page = self.client.get(reverse("day_detail", args=[day.pk]))
        self.assertContains(page, "With variance")
        self.assertContains(page, "short by 1 unit")
        self.assertContains(page, "short by $5.00")
        self.assertNotContains(page, "Reconcile and close day")

        # Step 5: abuse checks. Nothing below may add a row.
        before = row_counts()

        self.login(self.driver)
        response = self.correct(day, replacement, 1, "5.00", "Driver tries to correct")
        self.assertEqual(response.status_code, 403)

        # Re-sending the original sale request returns the original sale.
        response = self.sell(day, 6, "30.00", token=sale_token)
        self.assertEqual(response.status_code, 303)
        # A new sale after closure is refused.
        response = self.sell(day, 1, "5.00")
        self.assertEqual(response.status_code, 409)

        self.login(self.supervisor)
        response = self.correct(day, replacement, 4, "20.00", "After close")
        self.assertEqual(response.status_code, 409)
        response = self.reconcile(day, 15, "25.00", "Second try")
        self.assertEqual(response.status_code, 409)
        response = self.client.post(reverse("day_load", args=[day.pk]), {"quantity": 5})
        self.assertEqual(response.status_code, 409)

        self.assertEqual(row_counts(), before)
        self.assertEqual((stock_sum(day), cash_sum(day)), (15, 2500))


class SaleViewTests(PilotMixin, TestCase):
    """UI-04 at the view level: T-06 (atomicity), T-07 (duplicates), permissions."""

    def setUp(self):
        make_pilot(self)
        self.day = self.open_and_load(20)
        self.login(self.driver)

    def test_same_token_twice_posts_one_sale(self):
        token = uuid.uuid4()
        self.assertEqual(self.sell(self.day, 6, "30.00", token).status_code, 303)
        response = self.sell(self.day, 6, "30.00", token)
        self.assertEqual(response.status_code, 303)
        page = self.client.get(response["Location"])
        self.assertContains(page, "Sale already recorded")
        self.assertEqual(Sale.objects.count(), 1)
        self.assertEqual((stock_sum(self.day), cash_sum(self.day)), (14, 3000))

    def test_same_token_with_other_data_is_a_conflict(self):
        token = uuid.uuid4()
        self.sell(self.day, 6, "30.00", token)
        response = self.sell(self.day, 5, "25.00", token)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Sale.objects.count(), 1)

    def test_oversell_is_rejected_without_rows(self):
        before = row_counts()
        response = self.sell(self.day, 21, "105.00")
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "Available: 20 units", status_code=409)
        self.assertEqual(row_counts(), before)

    def test_wrong_cash_is_rejected_without_rows(self):
        before = row_counts()
        response = self.sell(self.day, 6, "25.00")
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Full cash payment is required", status_code=400)
        self.assertEqual(row_counts(), before)

    def test_invalid_quantities_are_rejected_without_rows(self):
        before = row_counts()
        for quantity in ["", "0", "-1", "2.5", "abc"]:
            with self.subTest(quantity=quantity):
                self.assertEqual(self.sell(self.day, quantity, "5.00").status_code, 400)
        self.assertEqual(row_counts(), before)

    def test_supervisor_cannot_post_a_sale(self):
        self.login(self.supervisor)
        self.assertEqual(self.sell(self.day, 1, "5.00").status_code, 403)
        self.assertEqual(Sale.objects.count(), 0)

    def test_unassigned_driver_cannot_post_or_view(self):
        self.login(self.other_driver)
        self.assertEqual(self.sell(self.day, 1, "5.00").status_code, 403)
        self.assertEqual(self.client.get(reverse("day_detail", args=[self.day.pk])).status_code, 403)
        self.assertEqual(Sale.objects.count(), 0)

    def test_get_is_not_allowed_on_sale_url(self):
        self.assertEqual(self.client.get(reverse("sale_create", args=[self.day.pk])).status_code, 405)

    def test_driver_page_shows_sale_form_and_no_supervisor_tools(self):
        page = self.client.get(reverse("day_detail", args=[self.day.pk]))
        self.assertContains(page, "Record sale and cash")
        self.assertNotContains(page, "Audit trail")
        self.assertNotContains(page, "Reconcile and close day")


class CorrectionViewTests(PilotMixin, TestCase):
    """UI-05 at the view level: T-10 and the supervisor-only rule."""

    def setUp(self):
        make_pilot(self)
        self.day = self.open_and_load(20)
        self.login(self.driver)
        self.sell(self.day, 6, "30.00")
        self.sale = Sale.objects.get(day=self.day)
        self.login(self.supervisor)

    def test_correction_page_prefills_the_sale(self):
        page = self.client.get(reverse("sale_correct_one", args=[self.day.pk, self.sale.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'value="6"')
        self.assertContains(page, "Test shop")

    def test_reason_is_required(self):
        before = row_counts()
        response = self.correct(self.day, self.sale, 5, "25.00", "")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(row_counts(), before)

    def test_wrong_replacement_cash_is_rejected(self):
        before = row_counts()
        response = self.correct(self.day, self.sale, 5, "30.00", "Fix")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(row_counts(), before)

    def test_replacement_cannot_exceed_stock(self):
        before = row_counts()
        response = self.correct(self.day, self.sale, 21, "105.00", "Fix")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(row_counts(), before)

    def test_reversed_sale_cannot_be_corrected_again(self):
        self.assertEqual(self.correct(self.day, self.sale, 5, "25.00", "Fix").status_code, 303)
        before = row_counts()
        response = self.correct(self.day, self.sale, 4, "20.00", "Again")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(row_counts(), before)
        self.assertEqual((stock_sum(self.day), cash_sum(self.day)), (15, 2500))

    def test_same_correction_token_twice_corrects_once(self):
        token = uuid.uuid4()
        self.assertEqual(self.correct(self.day, self.sale, 5, "25.00", "Fix", token).status_code, 303)
        self.assertEqual(self.correct(self.day, self.sale, 5, "25.00", "Fix", token).status_code, 303)
        self.assertEqual(Correction.objects.count(), 1)
        self.assertEqual((stock_sum(self.day), cash_sum(self.day)), (15, 2500))

    def test_driver_cannot_open_or_post_correction(self):
        self.login(self.driver)
        url = reverse("sale_correct_one", args=[self.day.pk, self.sale.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.correct(self.day, self.sale, 5, "25.00", "Fix").status_code, 403)
        self.assertEqual(Correction.objects.count(), 0)

    def test_sale_from_another_day_is_not_found(self):
        other_van = Van.objects.create(code="VAN-OTHER")
        other_day = VanDay.objects.create(
            van=other_van,
            product=self.product,
            driver=self.other_driver,
            opened_by=self.supervisor,
            day_date=timezone.localdate(),
        )
        url = reverse("sale_correct_one", args=[other_day.pk, self.sale.pk])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_list_form_correction_still_works(self):
        response = self.client.post(
            reverse("sale_correct", args=[self.day.pk]),
            {
                "original_sale": self.sale.pk,
                "replacement_customer": self.customer.pk,
                "replacement_quantity": 5,
                "replacement_cash_received": "25.00",
                "reason": "Quantity entered incorrectly",
                "request_token": str(uuid.uuid4()),
            },
        )
        self.assertEqual(response.status_code, 303)
        self.assertEqual((stock_sum(self.day), cash_sum(self.day)), (15, 2500))


class ReconcileAndAuditViewTests(PilotMixin, TestCase):
    """UI-06 / UI-07 at the view level."""

    def setUp(self):
        make_pilot(self)
        self.day = self.open_and_load(20)

    def test_matched_counts_close_as_matched_without_reason(self):
        response = self.reconcile(self.day, 20, "0.00")
        self.assertEqual(response.status_code, 303)
        rec = Reconciliation.objects.get(day=self.day)
        self.assertEqual(rec.status, Reconciliation.Status.MATCHED)
        page = self.client.get(reverse("day_detail", args=[self.day.pk]))
        self.assertContains(page, "Matched")

    def test_driver_cannot_reconcile(self):
        self.login(self.driver)
        self.assertEqual(self.reconcile(self.day, 20, "0.00").status_code, 403)
        self.assertFalse(Reconciliation.objects.exists())

    def test_negative_counts_are_rejected(self):
        self.assertEqual(self.reconcile(self.day, -1, "0.00").status_code, 400)
        self.assertEqual(self.reconcile(self.day, 20, "-1.00").status_code, 400)
        self.assertFalse(Reconciliation.objects.exists())

    def test_audit_is_supervisor_only(self):
        self.assertEqual(self.client.get(reverse("day_audit", args=[self.day.pk])).status_code, 200)
        self.login(self.driver)
        self.assertEqual(self.client.get(reverse("day_audit", args=[self.day.pk])).status_code, 403)
        self.client.logout()
        response = self.client.get(reverse("day_audit", args=[self.day.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_dashboard_lists_the_day_with_balances(self):
        page = self.client.get(reverse("home"))
        self.assertContains(page, "VAN-E2E")
        self.assertContains(page, "20 units")

    def test_driver_without_open_day_sees_message(self):
        self.reconcile(self.day, 20, "0.00")
        self.login(self.driver)
        page = self.client.get(reverse("home"))
        self.assertContains(page, "No open van day")


class FormatFilterTests(TestCase):
    def test_usd(self):
        self.assertEqual(usd(2500), "$25.00")
        self.assertEqual(usd(-500), "\u2212$5.00")
        self.assertEqual(usd(123456789), "$1,234,567.89")
        self.assertEqual(usd(None), "—")

    def test_signed(self):
        self.assertEqual(signed(6), "+6")
        self.assertEqual(signed(-1), "\u22121")
        self.assertEqual(signed(0), "0")
        self.assertEqual(signed_usd(2500), "+$25.00")
        self.assertEqual(signed_usd(-3000), "\u2212$30.00")

    def test_variance_label(self):
        self.assertEqual(variance_label(-1, "units"), "short by 1 unit")
        self.assertEqual(variance_label(3, "units"), "over by 3 units")
        self.assertEqual(variance_label(-500, "cash"), "short by $5.00")
        self.assertEqual(variance_label(0, "cash"), "matches")


class ConcurrentSaleTests(TransactionTestCase):
    """TDD T-07: two sales compete for the last units; the day lock prevents overselling."""

    def setUp(self):
        make_pilot(self)
        self.day = VanDay.objects.create(
            van=self.van,
            product=self.product,
            driver=self.driver,
            opened_by=self.supervisor,
            day_date=timezone.localdate(),
            status=VanDay.Status.ACTIVE,
            activated_at=timezone.now(),
        )
        StockMovement.objects.create(
            day=self.day, kind=StockMovement.Kind.LOAD, delta_qty=5, actor=self.supervisor
        )

    def _race(self, tokens, quantity):
        start = threading.Barrier(len(tokens))
        created, conflicts, errors = [], [], []

        def worker(token):
            try:
                start.wait()
                _, was_created = post_cash_sale(
                    user=self.driver,
                    day_id=self.day.pk,
                    customer_id=self.customer.pk,
                    quantity=quantity,
                    cash_received_cents=quantity * 500,
                    request_token=token,
                )
                created.append(was_created)
            except ServiceConflict as exc:
                conflicts.append(exc)
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker, args=(t,)) for t in tokens]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return created, conflicts, errors

    def test_two_sales_for_the_last_units_post_only_one(self):
        created, conflicts, errors = self._race([uuid.uuid4(), uuid.uuid4()], 4)
        self.assertEqual(errors, [])
        self.assertEqual(created, [True])
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(Sale.objects.count(), 1)
        self.assertEqual((stock_sum(self.day), cash_sum(self.day)), (1, 2000))

    def test_same_token_sent_twice_at_once_posts_one_sale(self):
        token = uuid.uuid4()
        created, conflicts, errors = self._race([token, token], 2)
        self.assertEqual(errors, [])
        self.assertEqual(conflicts, [])
        self.assertEqual(sorted(created), [False, True])
        self.assertEqual(Sale.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual((stock_sum(self.day), cash_sum(self.day)), (3, 1000))
