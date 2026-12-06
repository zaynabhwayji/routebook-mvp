# RB-10: ERD & Ledger Model Review

**Reviewer:** Mohamad Ali Eldirany (database)
**Reviewed:** `RouteBook_TDD_v0.1.md`, §3 (Data Model & ERD) and §4 (Schema & Data Integrity), checked against `RouteBook_PRD_v0.1.md` R1–R4 and E2E-01
**Date:** 2026-12-02 (outcomes added 2026-12-06)
**Jira:** RB-10 (the shared task list called it RB-5)
**Verdict:** **Approve with changes.** The ledger design is sound: append-only stock and cash movements, balances computed from the ledger, compensating corrections, and integer cents. The issues below are about rules the TDD states but doesn't yet say how to enforce, plus a few ambiguities to settle before RB-6 (writing the schema and migrations).

> **Note:** The ERD image and source (`assets/erd.png`, `.svg`, `.dot`) referenced in TDD §3.1 are not in the shared folder. This review uses the entity catalog and table definitions in the TDD text. **Action for the team leader:** share the diagram assets (or the editable package zip) so the diagram can be checked against the tables.

---

## A. Must fix before writing the schema (blocking)

| # | Issue | Where | Why it matters | Proposed fix |
|---|---|---|---|---|
| A1 | **The replacement sale's `request_token` is undefined.** `Sale.request_token` is required and unique, but in a correction the supervisor submits a `Correction.request_token`. The TDD doesn't say what token the replacement `Sale` gets. | §4.6, §4.9, UI-05 | The migration can't be written without deciding this. If each attempt generates a new random token, a retried correction can't be detected at the Sale level. | Give the replacement Sale the same token as the Correction (`Sale.request_token = Correction.request_token`). The two tables have separate unique indexes, so there's no conflict. Document this in §4.9. |
| A2 | **Duplicate loads with a different quantity aren't handled.** R1 says a duplicate load is "rejected or safely treated as already completed". The conditional unique constraint on `LOAD` blocks a second row, but loading has no token or fingerprint. A second submit with **25** instead of **20** would be reported as "already done" and the 25 silently ignored. | §4.5, UI-02, PRD R1 | The supervisor thinks 25 units were loaded when the ledger says 20. | Keep the DB constraint: at most one `LOAD` per day (unique on `day_id` where `kind='LOAD'`). In the service, return "already loaded" only when the quantity matches; return **409 Conflict** when it differs. Add this case to Saleh's R1 tests (RB-14). |
| A3 | **"Movement/sale product = day product" can't be enforced in the database as designed.** `StockMovement.product_id` and `Sale.product_id` repeat `VanDay.product_id`. Django 5.2 has no composite foreign keys, so nothing stops a mismatched row. | §4.5, §4.6 | A movement for the wrong SKU would quietly corrupt the day's stock balance. | Recommended: **drop `product_id` from `StockMovement`** and get it through `day` (one SKU per day in the pilot). Keep `Sale.product_id` as a historical snapshot, but check it in the service with a test. Alternative: add a raw-SQL composite FK `(day_id, product_id) → VanDay(id, product_id)` in a migration. |
| A4 | **There is no way to cancel a sale entirely.** A correction must create a replacement with `correct_quantity > 0`, so a sale that should never have been recorded (wrong shop, test entry) can't be reversed. | §4.9, UI-05, PRD R4 | It's a real-world gap and affects the schema: `replacement_sale_id` is currently required. | Team decision: either (a) explicitly keep it out of the pilot scope and note this in the PRD, or (b) make `replacement_sale_id` nullable and add a "void" correction. I recommend **(a)** for the pilot. |
| A5 | **The business date's time zone is unclear.** `settings.TIME_ZONE='UTC'`, but `day_date` is a Lebanese business date. A day opened after midnight UTC (02:00 Beirut time) or reconciled late in the evening can land on the wrong date, which breaks `UNIQUE(van_id, day_date)`. | §4.4, `config/settings.py` | The duplicate-day protection would fail around midnight. | Set `TIME_ZONE='Asia/Beirut'` (with `USE_TZ=True` kept) and compute `day_date` with `timezone.localdate()`. Timestamps are still stored in UTC. |

## B. Enforce in the database, not only in Python (strongly recommended)

The TDD lists these as validation rules. Each one can be a PostgreSQL `CHECK` or unique constraint through Django's `Meta.constraints`, so a bug in a service can't break them:

| # | Rule | Constraint |
|---|---|---|
| B1 | A movement's sign matches its kind | `StockMovement`: `(kind='LOAD' AND delta_qty>0 AND sale_id IS NULL) OR (kind='SALE' AND delta_qty<0 AND sale_id IS NOT NULL) OR (kind='SALE_REVERSAL' AND delta_qty>0 AND sale_id IS NOT NULL)`; the same pattern applies to `CashMovement` |
| B2 | One movement of each kind per sale | `UniqueConstraint(fields=['sale','kind'], condition=Q(sale__isnull=False))` on both ledgers |
| B3 | At most one open day per van | `UniqueConstraint(fields=['van'], condition=Q(status__in=['CREATED','ACTIVE']))` |
| B4 | A sale's total equals quantity × price | `CHECK (total_cents = quantity * unit_price_cents)` |
| B5 | Variances are correct | `CHECK (stock_variance = counted_qty - expected_qty)` and the same for cash. Alternatively, use PostgreSQL generated columns. |
| B6 | Reconciliation status and reason agree | `CHECK ((stock_variance=0 AND cash_variance_cents=0 AND status='MATCHED') OR (status='WITH_VARIANCE' AND length(trim(reason))>0))` |
| B7 | Closure fields agree | `CHECK ((status='CLOSED') = (closed_at IS NOT NULL))` on `VanDay` |
| B8 | Ledgers are append-only | A PostgreSQL trigger (added through a `RunSQL` migration) that **rejects UPDATE/DELETE** on `StockMovement`, `CashMovement`, `Payment` and `Correction`, and allows only the `POSTED→REVERSED` status change on `Sale`. TDD §4.11 asks to "restrict DB write paths", and this is the concrete way to do it. |

Some rules can't be checked inside a single row and stay in the service layer with tests: the payment amount equals the sale total, a reversal exactly cancels its original, a driver belongs to the Driver group, and a correction's sales belong to the same open day.

## C. Ambiguities to clarify in the TDD (non-blocking)

| # | Issue | Suggested wording or decision |
|---|---|---|
| C1 | Day states are written as `CREATED/ACTIVE/CLOSED` in §4.4, but UI-05 says "OPEN/ACTIVE" and the PRD says "open day". | Use `CREATED → ACTIVE → CLOSED` everywhere. |
| C2 | `opened_at` is required, but a day is `CREATED` before it's loaded, so "opened" is ambiguous. | Rename to `created_at` and add `activated_at` (set when the stock is loaded). |
| C3 | Can a replacement sale be corrected again? The schema allows it (the replacement is `POSTED`, so it could become the original in a new correction), but the PRD doesn't say. | Allow it. The correction chain stays auditable. State this explicitly. |
| C4 | `Sale.status` duplicates information already in the data: a sale is reversed exactly when a `Correction` row points to it. | Keep the column for simpler queries, but make sure it's only changed inside `correct_sale()` (trigger B8 enforces this). |
| C5 | `Payment` has no `actor_id`, unlike every other ledger table. | Add `actor_id`, or state that the actor comes from `Sale.actor`. |
| C6 | Only one `LOAD` per day means no top-up loads during the day. | That's fine for the pilot. Note it as an R2–R4+ limitation. |
| C7 | The TDD wants UUID primary keys, but the repo setting is `DEFAULT_AUTO_FIELD = BigAutoField`. | Declare `id = UUIDField(primary_key=True, default=uuid.uuid4, editable=False)` explicitly in each RouteBook model. The `User` table keeps its integer key. |

## D. Repository and environment differences that affect "Done: DB builds from scratch with one command"

| # | Finding | Owner | Suggested action |
|---|---|---|---|
| D1 | `SECRET_KEY` is hard-coded in the committed `config/settings.py`. The TDD (§6.3) says it must come from `.env` as `DJANGO_SECRET_KEY`. | Backend (Fakih) | Read it from the environment; rotate the key, since the current one is public in git history. |
| D2 | The repo uses `DB_NAME/DB_USER/...`, but the TDD lists `DATABASE_URL` or `POSTGRES_*`. There's no `.env.example`. | Backend / database | Pick one naming scheme, update the TDD, and add `.env.example`. |
| D3 | There's no Docker Compose file yet, and "one command" depends on it. | Database (me) + deployment | Provide `docker compose up` (PostgreSQL 16 + Django) and a management command that runs `migrate` and then seeds the data. |
| D4 | The `Supervisor` and `Driver` groups are needed for authorization, not only for the demo. | Database (me) | Create the groups in a **data migration**, so every database has them. Seed only the demo users and data. |

## E. Proposed plan for RB-6 / RB-7 (after the model is approved)

- **One Django app, `ledger`**, containing the models `Product`, `Customer`, `Van`, `VanDay`, `StockMovement`, `Sale`, `Payment`, `CashMovement`, `Correction` and `Reconciliation`. All foreign keys use `on_delete=PROTECT`, and the constraints come from sections A and B.
- **Migrations:** `0001_initial` (tables and constraints), `0002_roles` (the groups), `0003_ledger_immutability` (the triggers from B8).
- **Seed command `seed_routebook_demo` (RB-7):** creates `VAN-01`, `DAIRY-01` (500 cents), `SHOP-01`, `supervisor_demo` and `driver_demo`, with passwords read from environment variables. It's safe to run more than once (`get_or_create`). A demo-only `reset_routebook_demo` command clears the data.
- **One command:** `docker compose up --build`, with an entrypoint that runs `migrate`, then `seed_routebook_demo`, then starts the server.
- **Schema tests**, shared with Saleh: each CHECK or UNIQUE constraint rejects bad rows, the triggers block UPDATE/DELETE, and E2E-01's movements sum to 15 units and 2500 cents.

**Requested decisions from the team:** A1 (token), A2 (409 on a load with a different quantity), A3 (drop `StockMovement.product_id`), A4 (void sales out of scope), A5 (Asia/Beirut), and whether to accept the B8 triggers.

---

## F. Outcome: what the schema in PR #1 does for each item

| Item | Status | How it was handled |
|---|---|---|
| A1 Replacement-sale token | ✅ Resolved differently | The replacement `Sale` has `request_token = NULL`; the `Correction` row carries the token and fingerprint. `sale_token_fingerprint_pair` keeps token and fingerprint set together. |
| A2 Duplicate load with a different quantity | ⏳ Service layer (RB-31, backend) | The database allows at most one `LOAD` per day (`stockmove_one_load_per_day`). Returning 409 for a different quantity belongs in `load_stock()`. |
| A3 Product on stock movements | ✅ Applied (commit 5807454) | `StockMovement.product` was removed; the product is `day.product`. |
| A4 Cancel a sale with no replacement | ❓ Team decision (RB-29) | Not supported: `Correction.replacement_sale` is required. Recommendation: out of scope for the pilot. |
| A5 Time zone | ✅ Applied (commit a48a83f) | `TIME_ZONE = 'Asia/Beirut'`, the same as `feature/backend-arch`. Services should use `timezone.localdate()` for `day_date`. |
| B1–B7 Database constraints | ✅ Implemented | `CheckConstraint` and `UniqueConstraint` in `routebook/models.py`, each covered by a test in `routebook/tests/test_constraints.py`. |
| B8 Append-only ledger | ✅ Implemented | Migration 0003 triggers reject UPDATE and DELETE on the ledger tables. Only `Sale.status POSTED → REVERSED` is allowed. |
| C1/C2 Day states and timestamps | ✅ Implemented | `CREATED → ACTIVE → CLOSED` with `created_at`, `activated_at` and `closed_at`. `closed_at` is set exactly when the day is closed. |
| C3 Correcting a replacement | ✅ Allowed by the schema | A replacement is `POSTED`, so it can be corrected again. The TDD should say so. |
| C4 `Sale.status` | ✅ Guarded | Only the POSTED → REVERSED change is allowed (trigger). |
| C5 Payment actor | ✅ Applied (commit 36dd351) | `Payment.actor` added. Existing rows are filled from their sale. |
| C6 One load per day | ✅ As designed | Pilot limitation, noted for R2–R4. |
| C7 UUID primary keys | ✅ Implemented | Explicit `UUIDField` primary keys. `User` keeps its integer key. |
| D1 `SECRET_KEY` in git | ⏳ Backend | Still hard-coded in `config/settings.py`. Should be read from `.env` and the key rotated. |
| D2 Environment variable names | ✅ Settled | The repo uses `DB_*` and `ROUTEBOOK_*` (see `.env.example`). The TDD list should be updated to match. |
| D3 One-command build | ✅ Applied (commit 8806a8a) | `docker compose up --build` migrates, seeds and runs the server. |
| D4 Role groups | ✅ Implemented | Migration 0002 creates the `Supervisor` and `Driver` groups. |
