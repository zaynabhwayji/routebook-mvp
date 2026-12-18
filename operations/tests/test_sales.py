import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db.models import Sum
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from django.db import IntegrityError, close_old_connections
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from operations.services import sales
from operations.services.errors import (
    ServiceConflict,
    ServicePermissionError,
    ServiceValidationError,
)

from routebook.models import (
    CashMovement,
    Customer,
    Payment,
    Product,
    Sale,
    StockMovement,
    VanDay,
)


def make_sales_world(test):
    User = get_user_model()

    supervisors, _ = Group.objects.get_or_create(name="Supervisor")
    drivers, _ = Group.objects.get_or_create(name="Driver")

    test.supervisor = User.objects.create_user("sales_sup")
    test.supervisor.groups.add(supervisors)

    test.driver = User.objects.create_user("sales_driver")
    test.driver.groups.add(drivers)

    test.other_driver = User.objects.create_user("sales_driver2")
    test.other_driver.groups.add(drivers)

    test.van = VanDay._meta.get_field("van").related_model.objects.create(
        code="SALES-VAN-01"
    )

    test.product = Product.objects.create(
        sku="SALES-PRODUCT-01",
        name="Test product",
        unit_price_cents=500,
    )

    test.customer = Customer.objects.create(
        code="SALES-SHOP-01",
        display_name="Test shop",
    )

    test.day = VanDay.objects.create(
        van=test.van,
        product=test.product,
        driver=test.driver,
        opened_by=test.supervisor,
        day_date=timezone.localdate(),
        status=VanDay.Status.ACTIVE,
        activated_at=timezone.now(),
    )

    # Initial stock: 20 units.
    StockMovement.objects.create(
        day=test.day,
        kind=StockMovement.Kind.LOAD,
        delta_qty=20,
        actor=test.supervisor,
    )


class SalesServiceTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        make_sales_world(cls)

    def test_driver_posts_full_cash_sale(self):
        """A 6-unit sale at 500 cents must receive 3,000 cents in full."""
        token = uuid.uuid4()

        sale, created = sales.post_cash_sale(
            user=self.driver,
            day_id=self.day.pk,
            customer_id=self.customer.pk,
            quantity=6,
            cash_received_cents=3000,
            request_token=token,
        )

        self.assertTrue(created)

        # Sale assertions
        self.assertEqual(sale.quantity, 6)
        self.assertEqual(sale.unit_price_cents, 500)
        self.assertEqual(sale.total_cents, 3000)
        self.assertEqual(sale.status, Sale.Status.POSTED)
        self.assertEqual(sale.actor, self.driver)

        # Payment assertions
        payment = Payment.objects.get(sale=sale)
        self.assertEqual(payment.amount_cents, 3000)
        self.assertEqual(payment.method, Payment.Method.CASH)
        self.assertEqual(payment.actor, self.driver)

        # Stock ledger assertion
        stock_movement = StockMovement.objects.get(
            sale=sale,
            kind=StockMovement.Kind.SALE,
        )
        self.assertEqual(stock_movement.delta_qty, -6)

        # Cash ledger assertion
        cash_movement = CashMovement.objects.get(
            sale=sale,
            kind=CashMovement.Kind.RECEIPT,
        )
        self.assertEqual(cash_movement.delta_cents, 3000)

        # Final balances
        stock_total = self.day.stock_movements.aggregate(
            total=Sum("delta_qty")
        )["total"]

        cash_total = self.day.cash_movements.aggregate(
            total=Sum("delta_cents")
        )["total"]

        self.assertEqual(stock_total, 14)
        self.assertEqual(cash_total, 3000)

    def test_supervisor_cannot_post_a_sale(self):
        with self.assertRaises(ServicePermissionError):
            sales.post_cash_sale(
                user=self.supervisor,
                day_id=self.day.pk,
                customer_id=self.customer.pk,
                quantity=3,
                cash_received_cents=1500,
                request_token=uuid.uuid4(),
            )

        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(CashMovement.objects.count(), 0)
        self.assertEqual(self.day.stock_movements.count(), 1)

    def test_unassigned_driver_cannot_post_a_sale(self):
        with self.assertRaises(ServicePermissionError):
            sales.post_cash_sale(
                user=self.other_driver,
                day_id=self.day.pk,
                customer_id=self.customer.pk,
                quantity=3,
                cash_received_cents=1500,
                request_token=uuid.uuid4(),
            )

        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(CashMovement.objects.count(), 0)
        self.assertEqual(self.day.stock_movements.count(), 1)

    def test_invalid_quantities_are_rejected(self):
        invalid_quantities = (0, -1, "3", 2.5, True, None)

        for quantity in invalid_quantities:
            with self.subTest(quantity=quantity):
                with self.assertRaises(ServiceValidationError):
                    sales.post_cash_sale(
                        user=self.driver,
                        day_id=self.day.pk,
                        customer_id=self.customer.pk,
                        quantity=quantity,
                        cash_received_cents=1500,
                        request_token=uuid.uuid4(),
                    )

        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(self.day.stock_movements.count(), 1)

    def test_incorrect_cash_amount_is_rejected(self):
        for cash_amount in (1499, 1501):
            with self.subTest(cash_amount=cash_amount):
                with self.assertRaises(ServiceValidationError):
                    sales.post_cash_sale(
                        user=self.driver,
                        day_id=self.day.pk,
                        customer_id=self.customer.pk,
                        quantity=3,
                        cash_received_cents=cash_amount,
                        request_token=uuid.uuid4(),
                    )

        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(CashMovement.objects.count(), 0)

    def test_sale_cannot_exceed_available_stock(self):
        with self.assertRaises(ServiceConflict):
            sales.post_cash_sale(
                user=self.driver,
                day_id=self.day.pk,
                customer_id=self.customer.pk,
                quantity=21,
                cash_received_cents=10500,
                request_token=uuid.uuid4(),
            )

        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(CashMovement.objects.count(), 0)

        # The original 20 units must remain unchanged.
        self.assertEqual(self.day.stock_movements.count(), 1)

    def test_repeated_request_returns_existing_sale(self):
        token = uuid.uuid4()

        first_sale, first_created = sales.post_cash_sale(
            user=self.driver,
            day_id=self.day.pk,
            customer_id=self.customer.pk,
            quantity=3,
            cash_received_cents=1500,
            request_token=token,
        )

        second_sale, second_created = sales.post_cash_sale(
            user=self.driver,
            day_id=self.day.pk,
            customer_id=self.customer.pk,
            quantity=3,
            cash_received_cents=1500,
            request_token=token,
        )

        self.assertTrue(first_created)
        self.assertFalse(second_created)
        self.assertEqual(first_sale.pk, second_sale.pk)
        self.assertEqual(Sale.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 1)

        self.assertEqual(
            StockMovement.objects.filter(
                kind=StockMovement.Kind.SALE
            ).count(),
            1,
        )

        self.assertEqual(CashMovement.objects.count(), 1)

    def test_reusing_token_with_different_data_is_rejected(self):
        token = uuid.uuid4()

        sales.post_cash_sale(
            user=self.driver,
            day_id=self.day.pk,
            customer_id=self.customer.pk,
            quantity=3,
            cash_received_cents=1500,
            request_token=token,
        )

        with self.assertRaises(ServiceConflict):
            sales.post_cash_sale(
                user=self.driver,
                day_id=self.day.pk,
                customer_id=self.customer.pk,
                quantity=2,
                cash_received_cents=1000,
                request_token=token,
            )

        self.assertEqual(Sale.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(CashMovement.objects.count(), 1)

    def test_sale_cannot_be_posted_on_closed_day(self):
        VanDay.objects.filter(pk=self.day.pk).update(
            status=VanDay.Status.CLOSED,
            closed_at=timezone.now(),
        )

        with self.assertRaises(ServiceConflict):
            sales.post_cash_sale(
                user=self.driver,
                day_id=self.day.pk,
                customer_id=self.customer.pk,
                quantity=3,
                cash_received_cents=1500,
                request_token=uuid.uuid4(),
            )

        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(self.day.stock_movements.count(), 1)

    def test_sale_with_inactive_customer_is_rejected(self):
        Customer.objects.filter(pk=self.customer.pk).update(
            active=False
        )

        with self.assertRaises(ServiceValidationError):
            sales.post_cash_sale(
                user=self.driver,
                day_id=self.day.pk,
                customer_id=self.customer.pk,
                quantity=3,
                cash_received_cents=1500,
                request_token=uuid.uuid4(),
            )

        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)

    def test_sale_with_inactive_product_is_rejected(self):
        Product.objects.filter(pk=self.product.pk).update(
            active=False
        )

        with self.assertRaises(ServiceValidationError):
            sales.post_cash_sale(
                user=self.driver,
                day_id=self.day.pk,
                customer_id=self.customer.pk,
                quantity=3,
                cash_received_cents=1500,
                request_token=uuid.uuid4(),
            )

        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)

    def test_sale_transaction_rolls_back_if_cash_movement_fails(self):
        with patch(
            "operations.services.sales.CashMovement.objects.create",
            side_effect=IntegrityError("Simulated database failure"),
        ):
            with self.assertRaises(IntegrityError):
                sales.post_cash_sale(
                    user=self.driver,
                    day_id=self.day.pk,
                    customer_id=self.customer.pk,
                    quantity=3,
                    cash_received_cents=1500,
                    request_token=uuid.uuid4(),
                )

        # No partial sale must remain in the database.
        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)

        self.assertEqual(
            StockMovement.objects.filter(
                kind=StockMovement.Kind.SALE
            ).count(),
            0,
        )

        self.assertEqual(CashMovement.objects.count(), 0)

        # The original loading entry must still exist.
        self.assertEqual(
            StockMovement.objects.filter(
                day=self.day,
                kind=StockMovement.Kind.LOAD,
            ).count(),
            1,
        )

    def test_sale_total_cannot_exceed_integer_field_limit(self):
        Product.objects.filter(pk=self.product.pk).update(
            unit_price_cents=1_500_000_000
        )

        with self.assertRaises(ServiceValidationError):
            sales.post_cash_sale(
                user=self.driver,
                day_id=self.day.pk,
                customer_id=self.customer.pk,
                quantity=2,
                cash_received_cents=1_500_000_000,
                request_token=uuid.uuid4(),
            )

        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(CashMovement.objects.count(), 0)

    def test_invalid_cash_values_are_rejected(self):
        invalid_values = (
            "1500",
            0,
            -100,
            1.5,
            True,
            None,
            2_147_483_648,
        )

        for cash_amount in invalid_values:
            with self.subTest(cash_amount=cash_amount):
                with self.assertRaises(ServiceValidationError):
                    sales.post_cash_sale(
                        user=self.driver,
                        day_id=self.day.pk,
                        customer_id=self.customer.pk,
                        quantity=3,
                        cash_received_cents=cash_amount,
                        request_token=uuid.uuid4(),
                    )

        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(CashMovement.objects.count(), 0)
        self.assertEqual(self.day.stock_movements.count(), 1)

class SalesConcurrencyTests(TransactionTestCase):

    reset_sequences = True

    def setUp(self):
        make_sales_world(self)

    def test_concurrent_sales_cannot_oversell_stock(self):
        barrier = Barrier(2)

        def submit_sale():
            close_old_connections()

            try:
                barrier.wait(timeout=10)

                try:
                    sale, created = sales.post_cash_sale(
                        user=self.driver,
                        day_id=self.day.pk,
                        customer_id=self.customer.pk,
                        quantity=12,
                        cash_received_cents=6000,
                        request_token=uuid.uuid4(),
                    )

                    return ("success", sale.pk, created)

                except ServiceConflict:
                    return ("conflict", None, False)

            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(submit_sale),
                executor.submit(submit_sale),
            ]

            results = [future.result(timeout=30) for future in futures]

        # Exactly one sale must succeed.
        successes = [
            result for result in results
            if result[0] == "success"
        ]

        conflicts = [
            result for result in results
            if result[0] == "conflict"
        ]

        self.assertEqual(len(successes), 1)
        self.assertEqual(len(conflicts), 1)

        # Only one sale and its related records must exist.
        self.assertEqual(Sale.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 1)

        self.assertEqual(
            StockMovement.objects.filter(
                day=self.day,
                kind=StockMovement.Kind.SALE,
            ).count(),
            1,
        )

        self.assertEqual(
            CashMovement.objects.filter(
                day=self.day,
                kind=CashMovement.Kind.RECEIPT,
            ).count(),
            1,
        )

        # 20 initial units - 12 sold = 8 remaining.
        stock_total = self.day.stock_movements.aggregate(
            total=Sum("delta_qty")
        )["total"]

        self.assertEqual(stock_total, 8)

        # One successful sale of 12 × 500 cents.
        cash_total = self.day.cash_movements.aggregate(
            total=Sum("delta_cents")
        )["total"]

        self.assertEqual(cash_total, 6000)