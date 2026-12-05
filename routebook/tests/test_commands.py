"""RB-7: tests for seed_routebook_demo and reset_routebook_demo."""

import datetime
import io
import os
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from routebook.models import Customer, Product, StockMovement, Van, VanDay

TEST_PASSWORDS = {
    "ROUTEBOOK_DEMO_SUPERVISOR_PASSWORD": "test-supervisor-pw",
    "ROUTEBOOK_DEMO_DRIVER_PASSWORD": "test-driver-pw",
}


def run(command, *args):
    """Run a management command and return what it printed."""
    out = io.StringIO()
    call_command(command, *args, stdout=out, stderr=out)
    return out.getvalue()


@mock.patch.dict(os.environ, TEST_PASSWORDS)
class SeedCommandTests(TestCase):
    def test_seed_creates_demo_data(self):
        run("seed_routebook_demo")

        self.assertTrue(Van.objects.filter(code="VAN-01").exists())
        product = Product.objects.get(sku="DAIRY-01")
        self.assertEqual(product.name, "Sample dairy carton")
        self.assertEqual(product.unit_price_cents, 500)
        self.assertEqual(
            Customer.objects.get(code="SHOP-01").display_name, "Sample Minimarket"
        )

        User = get_user_model()
        supervisor = User.objects.get(username="supervisor_demo")
        driver = User.objects.get(username="driver_demo")
        self.assertTrue(supervisor.groups.filter(name="Supervisor").exists())
        self.assertTrue(driver.groups.filter(name="Driver").exists())
        self.assertTrue(supervisor.check_password("test-supervisor-pw"))
        self.assertTrue(driver.check_password("test-driver-pw"))

    def test_seed_twice_creates_no_duplicates(self):
        run("seed_routebook_demo")
        run("seed_routebook_demo")

        self.assertEqual(Van.objects.filter(code="VAN-01").count(), 1)
        self.assertEqual(Product.objects.filter(sku="DAIRY-01").count(), 1)
        self.assertEqual(Customer.objects.filter(code="SHOP-01").count(), 1)
        self.assertEqual(
            get_user_model()
            .objects.filter(username__in=["supervisor_demo", "driver_demo"])
            .count(),
            2,
        )
        self.assertEqual(Group.objects.filter(name="Supervisor").count(), 1)

    def test_seed_creates_no_van_day_or_movements(self):
        run("seed_routebook_demo")
        self.assertEqual(VanDay.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_seed_never_prints_passwords(self):
        output = run("seed_routebook_demo")
        for password in TEST_PASSWORDS.values():
            self.assertNotIn(password, output)

    def test_seed_fails_when_a_password_is_missing(self):
        with mock.patch.dict(os.environ, {"ROUTEBOOK_DEMO_DRIVER_PASSWORD": ""}):
            with self.assertRaisesMessage(
                CommandError, "ROUTEBOOK_DEMO_DRIVER_PASSWORD"
            ):
                run("seed_routebook_demo")
        # Nothing was written.
        self.assertFalse(Van.objects.filter(code="VAN-01").exists())


@mock.patch.dict(os.environ, TEST_PASSWORDS)
class ResetCommandTests(TestCase):
    @override_settings(ROUTEBOOK_ENV="production", DEBUG=True)
    def test_refuses_when_env_is_not_development(self):
        with self.assertRaisesMessage(CommandError, "ROUTEBOOK_ENV"):
            run("reset_routebook_demo", "--yes-delete-demo-data")

    @override_settings(ROUTEBOOK_ENV="", DEBUG=True)
    def test_refuses_when_env_is_missing(self):
        with self.assertRaisesMessage(CommandError, "ROUTEBOOK_ENV"):
            run("reset_routebook_demo", "--yes-delete-demo-data")

    @override_settings(ROUTEBOOK_ENV="development", DEBUG=False)
    def test_refuses_when_debug_is_off(self):
        with self.assertRaisesMessage(CommandError, "DEBUG"):
            run("reset_routebook_demo", "--yes-delete-demo-data")

    @override_settings(ROUTEBOOK_ENV="development", DEBUG=True)
    def test_refuses_without_confirmation_flag(self):
        Van.objects.create(code="KEEP-ME")
        with self.assertRaisesMessage(CommandError, "--yes-delete-demo-data"):
            run("reset_routebook_demo")
        self.assertTrue(Van.objects.filter(code="KEEP-ME").exists())

    @override_settings(ROUTEBOOK_ENV="development", DEBUG=True)
    def test_reset_empties_ledger_and_reseeds(self):
        run("seed_routebook_demo")
        User = get_user_model()
        other_user = User.objects.create_user("not_a_demo_user")
        driver = User.objects.get(username="driver_demo")
        day = VanDay.objects.create(
            van=Van.objects.get(code="VAN-01"),
            product=Product.objects.get(sku="DAIRY-01"),
            driver=driver,
            opened_by=driver,
            day_date=datetime.date(2026, 12, 1),
        )
        # A ledger row: DELETE would be blocked by the trigger, TRUNCATE is not.
        StockMovement.objects.create(
            day=day, product=day.product, kind="LOAD", delta_qty=10, actor=driver
        )

        output = run("reset_routebook_demo", "--yes-delete-demo-data")

        self.assertIn("Emptying RouteBook tables in database", output)
        self.assertEqual(VanDay.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), 0)
        self.assertTrue(Van.objects.filter(code="VAN-01").exists())
        self.assertTrue(User.objects.filter(username="driver_demo").exists())
        self.assertTrue(User.objects.filter(pk=other_user.pk).exists())
        for password in TEST_PASSWORDS.values():
            self.assertNotIn(password, output)
