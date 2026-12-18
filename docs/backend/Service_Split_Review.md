# RB-30: Backend Service Split Review

**Reviewed:** `RouteBook_TDD_v0.1.md` §2.2–2.3 (components and request flow), §4.11–4.12 (integrity and concurrency) and §5 (interface contracts), checked against the `operations` app layout on `feature/backend-arch`
**Reviewer:** Mohamad Ali Eldirany. This task was planned for Mohamed Fakih and taken over with the team's agreement.
**Date:** 2026-12-07
**Verdict:** **Approve.** One Django process, with thin views calling transaction-safe domain services, fits a four-requirement pilot. The `operations` layout matches the TDD. The notes below are about where each rule lives, so the four services stay consistent.

## 1. Layout

| Layer | Where | Responsibility |
|---|---|---|
| Models | `routebook/models.py` (PR #1) | Tables, plus every rule PostgreSQL can enforce on its own (constraints and triggers) |
| Domain services | `operations/services/*.py` | Every write. Each public function is one `transaction.atomic()` that locks the `VanDay` row with `select_for_update()` |
| Permissions | `operations/permissions.py` | Role checks (`Supervisor` / `Driver` group) and assigned-driver checks, called by **both** views and services |
| Forms | `operations/forms.py` | Input shape only: type, range, required fields. No business rules. |
| Views | `operations/views.py` | Authenticate, call a form, call one service, turn its result or error into a response (Post/Redirect/Get) |

**`operations/models.py` should stay empty.** All models live in `routebook`, so the schema has one owner and one migration history.

## 2. One service per TDD operation

| TDD operation | Service module | Function | Requirement |
|---|---|---|---|
| UI-01 create day | `services/van_day.py` | `open_day()` | R1 |
| UI-02 load | `services/stock.py` | `load_stock()` | R1 |
| UI-03 balances | `services/stock.py` | `available_stock()` (read-only) | R1–R3 |
| UI-04 sale | `services/sales.py` | `post_cash_sale()` | R2 |
| UI-05 correction | `services/corrections.py` | `correct_sale()` | R4 |
| UI-06 close | `services/reconciliation.py` | `close_day()` | R3 |

## 3. Findings

| # | Finding | Recommendation |
|---|---|---|
| S1 | The TDD has services "repeat critical checks", but doesn't say what a service returns on a rule violation. Without a convention, each view will handle errors differently. | Use one small set of exceptions in `services/errors.py`: `ServiceValidationError` → 400, `ServicePermissionError` → 403, `ServiceConflict` → 409. Views map them in one place. **Implemented for R1.** |
| S2 | Idempotency is split between the database (unique constraints) and the services (token and fingerprint checks). A service that catches `IntegrityError` *after* the insert has already rolled back the whole transaction. | Check for the existing row **under the `VanDay` lock** before inserting. Treat the database constraint as the last line of defence, not as the normal path. **Implemented for R1** (`load_stock`). |
| S3 | `day_date` has no single source. | Always use `django.utils.timezone.localdate()` (Asia/Beirut). Never take it from the browser. **Implemented** in `open_day()`. |
| S4 | The TDD's "UI-01 creation and UI-02 load can be one screen" could tempt someone to merge the two services into one. | Keep them separate: a load is only valid on a `CREATED` day. One screen can call both. |
| S5 | `available_stock` and the expected cash must always come from ledger sums (TDD D-02). | No cached counters on `VanDay`. `available_stock()` is a `SUM(delta_qty)` over the day's movements. |
| S6 | `operations/tests.py` and the `operations/tests/` package both exist. Python imports the package, so `tests.py` is silently ignored. | Remove `operations/tests.py` and keep the package. **Done on this branch.** |
| S7 | Role checks that only hide buttons are not security (TDD §6.3). | Every view checks the role, and every service checks it again. R1 tests cover a driver posting directly to the load URL. |

## 4. R1 contract (as built)

`load_stock(user, day_id, quantity)` returns `(movement, created)`:

- The user must be a supervisor; otherwise `ServicePermissionError`.
- `quantity` must be a whole number ≥ 1; otherwise `ServiceValidationError`.
- The day is locked. A `CLOSED` day raises `ServiceConflict`.
- If the day already has a `LOAD` with the **same** quantity, the existing movement is returned with `created=False` and **no stock is added**. The page says "already loaded".
- If the existing `LOAD` has a **different** quantity, it raises `ServiceConflict` (409). This is review item A2.
- Otherwise it inserts `LOAD +quantity`, sets the day to `ACTIVE` with `activated_at`, and returns `created=True`.
