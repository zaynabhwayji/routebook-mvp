"""
Empty the RouteBook domain tables and reload the demo data (RB-7).

This destroys data, so it has three safety checks. It refuses to run unless:
  1. settings.ROUTEBOOK_ENV is exactly "development" (missing = refuse),
  2. settings.DEBUG is True,
  3. the flag --yes-delete-demo-data is given.

What it does:
  * prints which database (name and host) it is about to empty,
  * TRUNCATEs every RouteBook domain table. TRUNCATE is used on purpose:
    the append-only triggers (migration 0003) are row triggers, which fire
    on UPDATE/DELETE but not on TRUNCATE,
  * deletes only the two demo users (other users are left alone),
  * runs seed_routebook_demo.
"""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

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

DOMAIN_MODELS = [
    Reconciliation,
    Correction,
    CashMovement,
    Payment,
    StockMovement,
    Sale,
    VanDay,
    Customer,
    Product,
    Van,
]

DEMO_USERNAMES = ["supervisor_demo", "driver_demo"]


class Command(BaseCommand):
    help = "DEVELOPMENT ONLY: delete all RouteBook data and reload the demo seed."

    def add_arguments(self, parser):
        parser.add_argument(
            "--yes-delete-demo-data",
            action="store_true",
            help="Required. Confirms you really want to delete all RouteBook data.",
        )

    def handle(self, *args, **options):
        routebook_env = getattr(settings, "ROUTEBOOK_ENV", "")
        if routebook_env != "development":
            raise CommandError(
                f"Refusing to reset: ROUTEBOOK_ENV is {routebook_env!r}, "
                "it must be 'development'."
            )
        if not settings.DEBUG:
            raise CommandError("Refusing to reset: DEBUG is not True.")
        if not options["yes_delete_demo_data"]:
            raise CommandError(
                "Refusing to reset: pass --yes-delete-demo-data to confirm."
            )

        db = connection.settings_dict
        self.stdout.write(
            f"Emptying RouteBook tables in database {db['NAME']!r} "
            f"on host {db['HOST'] or 'localhost'!r}:{db['PORT'] or '5432'}"
        )

        tables = ", ".join(
            connection.ops.quote_name(model._meta.db_table) for model in DOMAIN_MODELS
        )
        with transaction.atomic():
            with connection.cursor() as cursor:
                # Django creates foreign keys as DEFERRABLE INITIALLY DEFERRED.
                # PostgreSQL refuses TRUNCATE while deferred checks are still
                # pending in the same transaction, so run them now.
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE;")
                # CASCADE also empties any other table that references these.
                cursor.execute(f"TRUNCATE TABLE {tables} CASCADE;")
            get_user_model().objects.filter(username__in=DEMO_USERNAMES).delete()
            call_command("seed_routebook_demo", stdout=self.stdout)

        self.stdout.write(self.style.SUCCESS("RouteBook demo data reset."))
