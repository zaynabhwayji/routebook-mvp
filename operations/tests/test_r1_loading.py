"""
R1: a supervisor opens a van day and loads 20 units (PRD R1, TDD T-01 / T-05).

Done when: one open day and one +20 stock entry exist, and a repeated load adds nothing.
"""

import threading

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from operations.services.errors import (
    ServiceConflict,
    ServicePermissionError,
    ServiceValidationError,
)
from operations.services.stock import available_stock, load_stock
from operations.services.van_day import open_day
from routebook.models import Product, StockMovement, Van, VanDay


def make_world(test):
    User = get_user_model()
    supervisors, _ = Group.objects.get_or_create(name="Supervisor")
    drivers, _ = Group.objects.get_or_create(name="Driver")
    test.supervisor = User.objects.create_user("sup", password="pw-sup-123")
    test.supervisor.groups.add(supervisors)
    test.driver = User.objects.create_user("drv", password="pw-drv-123")
    test.driver.groups.add(drivers)
    test.other_driver = User.objects.create_user("drv2", password="pw-drv2-123")
    test.other_driver.groups.add(drivers)
    test.van = Van.objects.create(code="VAN-01")
    test.product = Product.objects.create(sku="DAIRY-01", name="Sample dairy carton", unit_price_cents=500)


class OpenDayServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_world(cls)

    def test_supervisor_opens_day_for_today(self):
        day, created = open_day(self.supervisor, self.van, self.driver, self.product)
        self.assertTrue(created)
        self.assertEqual(day.status, VanDay.Status.CREATED)
        self.assertEqual(day.day_date, timezone.localdate())
        self.assertEqual(day.opened_by, self.supervisor)

    def test_opening_twice_returns_the_same_day(self):
        first, _ = open_day(self.supervisor, self.van, self.driver, self.product)
        second, created = open_day(self.supervisor, self.van, self.driver, self.product)
        self.assertFalse(created)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(VanDay.objects.count(), 1)

    def test_driver_cannot_open_a_day(self):
        with self.assertRaises(ServicePermissionError):
            open_day(self.driver, self.van, self.driver, self.product)
        self.assertEqual(VanDay.objects.count(), 0)

    def test_assigned_user_must_be_a_driver(self):
        with self.assertRaises(ServiceValidationError):
            open_day(self.supervisor, self.van, self.supervisor, self.product)

    def test_same_van_with_another_driver_is_a_conflict(self):
        open_day(self.supervisor, self.van, self.driver, self.product)
        with self.assertRaises(ServiceConflict):
            open_day(self.supervisor, self.van, self.other_driver, self.product)
        self.assertEqual(VanDay.objects.count(), 1)

    def test_inactive_van_is_rejected(self):
        self.van.active = False
        self.van.save()
        with self.assertRaises(ServiceValidationError):
            open_day(self.supervisor, self.van, self.driver, self.product)


class LoadStockServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_world(cls)

    def setUp(self):
        self.day, _ = open_day(self.supervisor, self.van, self.driver, self.product)

    def loads(self):
        return StockMovement.objects.filter(day=self.day, kind=StockMovement.Kind.LOAD)

    def test_load_20_creates_one_entry_and_activates_the_day(self):
        """T-01: one open day, one +20 LOAD, available stock 20."""
        movement, created = load_stock(self.supervisor, self.day.pk, 20)
        self.day.refresh_from_db()
        self.assertTrue(created)
        self.assertEqual(movement.delta_qty, 20)
        self.assertEqual(movement.actor, self.supervisor)
        self.assertEqual(self.loads().count(), 1)
        self.assertEqual(available_stock(self.day), 20)
        self.assertEqual(self.day.status, VanDay.Status.ACTIVE)
        self.assertIsNotNone(self.day.activated_at)

    def test_repeated_load_adds_nothing(self):
        first, _ = load_stock(self.supervisor, self.day.pk, 20)
        again, created = load_stock(self.supervisor, self.day.pk, 20)
        self.assertFalse(created)
        self.assertEqual(again.pk, first.pk)
        self.assertEqual(self.loads().count(), 1)
        self.assertEqual(available_stock(self.day), 20)

    def test_second_load_with_another_quantity_is_a_conflict(self):
        """Review A2: never report 'already done' for a different amount."""
        load_stock(self.supervisor, self.day.pk, 20)
        with self.assertRaises(ServiceConflict):
            load_stock(self.supervisor, self.day.pk, 25)
        self.assertEqual(available_stock(self.day), 20)

    def test_invalid_quantities_change_nothing(self):
        for bad in (0, -5, "20", 2.5, True, None):
            with self.subTest(quantity=bad):
                with self.assertRaises(ServiceValidationError):
                    load_stock(self.supervisor, self.day.pk, bad)
        self.assertEqual(self.loads().count(), 0)
        self.day.refresh_from_db()
        self.assertEqual(self.day.status, VanDay.Status.CREATED)

    def test_driver_cannot_load(self):
        """T-05: a driver trying to load is refused and no stock is added."""
        with self.assertRaises(ServicePermissionError):
            load_stock(self.driver, self.day.pk, 20)
        self.assertEqual(self.loads().count(), 0)

    def test_closed_day_cannot_be_loaded(self):
        VanDay.objects.filter(pk=self.day.pk).update(
            status=VanDay.Status.CLOSED, closed_at=timezone.now()
        )
        with self.assertRaises(ServiceConflict):
            load_stock(self.supervisor, self.day.pk, 20)
        self.assertEqual(self.loads().count(), 0)


class R1ViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_world(cls)

    def open_and_get_day(self):
        self.client.force_login(self.supervisor)
        response = self.client.post(
            reverse("day_new"),
            {"van": self.van.pk, "driver": self.driver.pk, "product": self.product.pk},
        )
        self.assertEqual(response.status_code, 303)
        return VanDay.objects.get()

    def load(self, day, quantity):
        return self.client.post(reverse("day_load", args=[day.pk]), {"quantity": quantity})

    def test_anonymous_user_is_sent_to_login(self):
        response = self.client.get(reverse("day_new"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_login_page_renders(self):
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)

    def test_supervisor_opens_and_loads_20(self):
        day = self.open_and_get_day()
        response = self.load(day, "20")
        self.assertEqual(response.status_code, 303)
        page = self.client.get(response["Location"])
        self.assertContains(page, "Loaded 20 units of DAIRY-01.")
        self.assertContains(page, "20 units")
        self.assertEqual(available_stock(day), 20)

    def test_resubmitting_the_load_adds_nothing(self):
        day = self.open_and_get_day()
        self.load(day, "20")
        response = self.load(day, "20")
        self.assertEqual(response.status_code, 303)
        page = self.client.get(response["Location"])
        self.assertContains(page, "Nothing was added.")
        self.assertEqual(StockMovement.objects.filter(day=day).count(), 1)
        self.assertEqual(available_stock(day), 20)

    def test_different_second_quantity_returns_409(self):
        day = self.open_and_get_day()
        self.load(day, "20")
        response = self.load(day, "25")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(available_stock(day), 20)

    def test_invalid_quantities_return_400_and_add_nothing(self):
        day = self.open_and_get_day()
        for bad in ("", "abc", "0", "-3", "2.5"):
            with self.subTest(quantity=bad):
                self.assertEqual(self.load(day, bad).status_code, 400)
        self.assertEqual(StockMovement.objects.filter(day=day).count(), 0)

    def test_driver_posting_a_load_gets_403(self):
        day = self.open_and_get_day()
        self.client.force_login(self.driver)
        self.assertEqual(self.load(day, "20").status_code, 403)
        self.assertEqual(StockMovement.objects.filter(day=day).count(), 0)

    def test_driver_cannot_open_a_day(self):
        self.client.force_login(self.driver)
        self.assertEqual(self.client.get(reverse("day_new")).status_code, 403)

    def test_assigned_driver_sees_the_day_other_driver_does_not(self):
        day = self.open_and_get_day()
        self.load(day, "20")
        self.client.force_login(self.driver)
        self.assertRedirects(self.client.get(reverse("home")), reverse("day_detail", args=[day.pk]))
        self.assertContains(self.client.get(reverse("day_detail", args=[day.pk])), "20 units")
        self.client.force_login(self.other_driver)
        self.assertEqual(self.client.get(reverse("day_detail", args=[day.pk])).status_code, 403)


class ConcurrentLoadTests(TransactionTestCase):
    """Two loads submitted at the same moment: the VanDay lock lets only one insert."""

    def setUp(self):
        make_world(self)
        self.day, _ = open_day(self.supervisor, self.van, self.driver, self.product)

    def test_two_simultaneous_loads_post_one_entry(self):
        start = threading.Barrier(2)
        results, errors = [], []

        def worker():
            try:
                start.wait()
                results.append(load_stock(self.supervisor, self.day.pk, 20)[1])
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(StockMovement.objects.filter(day=self.day).count(), 1)
        self.assertEqual(available_stock(self.day), 20)
