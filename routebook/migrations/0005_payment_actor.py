"""
Add Payment.actor: the user who took the cash (review item C5).

Existing payments get the actor of their sale. Payment rows are append-only
(trigger from migration 0003), so the trigger is switched off only for the
one UPDATE that fills the new column, inside this migration's transaction.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

FILL_ACTOR = """
ALTER TABLE routebook_payment DISABLE TRIGGER routebook_payment_append_only;
UPDATE routebook_payment p
   SET actor_id = s.actor_id
  FROM routebook_sale s
 WHERE s.id = p.sale_id;
-- Django's foreign keys are DEFERRABLE, so the UPDATE above queued FK checks.
-- Run them now: PostgreSQL refuses ALTER TABLE while checks are pending.
SET CONSTRAINTS ALL IMMEDIATE;
ALTER TABLE routebook_payment ENABLE TRIGGER routebook_payment_append_only;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("routebook", "0004_stockmovement_drop_product"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # 1. Add the column as nullable so existing rows are allowed.
        migrations.AddField(
            model_name="payment",
            name="actor",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="payments",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        # 2. Copy the actor from each payment's sale.
        migrations.RunSQL(sql=FILL_ACTOR, reverse_sql=migrations.RunSQL.noop),
        # 3. From now on every payment must have an actor.
        migrations.AlterField(
            model_name="payment",
            name="actor",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="payments",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
