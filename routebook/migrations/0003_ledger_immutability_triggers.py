"""
Make the ledger append-only at the database level.

Python code can be bypassed (admin, shell, a bug, a raw SQL query), so the
rule "ledger rows are never changed or deleted" is enforced by PostgreSQL
triggers that run BEFORE every UPDATE or DELETE:

* StockMovement, CashMovement, Payment, Correction, Reconciliation:
  any UPDATE or DELETE raises an error. Mistakes are fixed by adding new
  rows (reversals / corrections), never by editing old ones.
* Sale: DELETE is rejected. UPDATE is allowed only when the one and only
  change is status POSTED -> REVERSED (needed when a sale is corrected).

The error uses SQLSTATE 23001 (restrict_violation), which Django reports
as django.db.IntegrityError, like other constraint violations.

Note: row triggers do not fire on TRUNCATE. reset_routebook_demo relies on
that to empty the demo database.
"""

from django.db import migrations

APPEND_ONLY_TABLES = [
    "routebook_stockmovement",
    "routebook_cashmovement",
    "routebook_payment",
    "routebook_correction",
    "routebook_reconciliation",
]

CREATE_FUNCTIONS = """
CREATE FUNCTION routebook_reject_ledger_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% on % is not allowed: ledger rows are append-only',
        TG_OP, TG_TABLE_NAME
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION routebook_guard_sale_change() RETURNS trigger AS $$
BEGIN
    -- Allowed: POSTED -> REVERSED with every other column unchanged.
    -- to_jsonb(row) - 'status' compares all columns except status.
    IF TG_OP = 'UPDATE'
       AND OLD.status = 'POSTED'
       AND NEW.status = 'REVERSED'
       AND (to_jsonb(NEW) - 'status') = (to_jsonb(OLD) - 'status') THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION '% on routebook_sale is not allowed: only status POSTED -> REVERSED may change',
        TG_OP
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;
"""

DROP_FUNCTIONS = """
DROP FUNCTION IF EXISTS routebook_guard_sale_change();
DROP FUNCTION IF EXISTS routebook_reject_ledger_change();
"""

CREATE_TRIGGERS = [
    f"""
    CREATE TRIGGER {table}_append_only
    BEFORE UPDATE OR DELETE ON {table}
    FOR EACH ROW EXECUTE FUNCTION routebook_reject_ledger_change();
    """
    for table in APPEND_ONLY_TABLES
] + [
    """
    CREATE TRIGGER routebook_sale_guard
    BEFORE UPDATE OR DELETE ON routebook_sale
    FOR EACH ROW EXECUTE FUNCTION routebook_guard_sale_change();
    """
]

DROP_TRIGGERS = [
    f"DROP TRIGGER IF EXISTS {table}_append_only ON {table};"
    for table in APPEND_ONLY_TABLES
] + ["DROP TRIGGER IF EXISTS routebook_sale_guard ON routebook_sale;"]


class Migration(migrations.Migration):
    dependencies = [
        ("routebook", "0002_create_role_groups"),
    ]

    operations = [
        migrations.RunSQL(sql=CREATE_FUNCTIONS, reverse_sql=DROP_FUNCTIONS),
        migrations.RunSQL(sql=CREATE_TRIGGERS, reverse_sql=DROP_TRIGGERS),
    ]
