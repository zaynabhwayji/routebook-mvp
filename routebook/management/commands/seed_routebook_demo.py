"""
Load the RouteBook demo master data (RB-7).

Creates (or updates) exactly:
  * van VAN-01
  * product DAIRY-01 "Sample dairy carton", 500 cents
  * customer SHOP-01 "Sample Minimarket"
  * user supervisor_demo in group Supervisor
  * user driver_demo in group Driver

It is idempotent: every object is looked up by its natural key (code, sku,
username) and updated in place, so running it twice creates no duplicates.
It creates no VanDay and no ledger rows.

Passwords come from the environment, never from the code:
  ROUTEBOOK_DEMO_SUPERVISOR_PASSWORD
  ROUTEBOOK_DEMO_DRIVER_PASSWORD
They are never printed.
"""

import os

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from routebook.models import Customer, Product, Van

DEMO_USERS = [
    # (username, group name, environment variable holding the password)
    ("supervisor_demo", "Supervisor", "ROUTEBOOK_DEMO_SUPERVISOR_PASSWORD"),
    ("driver_demo", "Driver", "ROUTEBOOK_DEMO_DRIVER_PASSWORD"),
]


class Command(BaseCommand):
    help = "Create or update the RouteBook demo van, product, customer and users."

    def handle(self, *args, **options):
        # Check every password first, so we fail before writing anything.
        passwords = {}
        missing = []
        for username, _group, env_var in DEMO_USERS:
            value = os.environ.get(env_var, "")
            if not value:
                missing.append(env_var)
            passwords[username] = value
        if missing:
            raise CommandError(
                "Missing environment variable(s): " + ", ".join(missing)
            )

        # All or nothing: if any step fails, nothing is saved.
        with transaction.atomic():
            Van.objects.update_or_create(code="VAN-01", defaults={"active": True})
            Product.objects.update_or_create(
                sku="DAIRY-01",
                defaults={
                    "name": "Sample dairy carton",
                    "unit_price_cents": 500,
                    "active": True,
                },
            )
            Customer.objects.update_or_create(
                code="SHOP-01",
                defaults={"display_name": "Sample Minimarket", "active": True},
            )

            User = get_user_model()
            for username, group_name, _env_var in DEMO_USERS:
                # Groups are created by migration 0002; get_or_create is a
                # safety net if someone deleted them.
                group, _ = Group.objects.get_or_create(name=group_name)
                user, _ = User.objects.get_or_create(username=username)
                user.is_active = True
                user.set_password(passwords[username])
                user.save()
                user.groups.add(group)

        self.stdout.write(
            self.style.SUCCESS(
                "Demo data ready: VAN-01, DAIRY-01, SHOP-01, "
                "supervisor_demo, driver_demo."
            )
        )
