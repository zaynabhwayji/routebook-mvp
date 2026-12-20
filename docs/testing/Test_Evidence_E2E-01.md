# Test Evidence: TDD Test Matrix and PRD E2E-01

**Tasks:** RB-14 (define R1 and ledger regression tests), RB-15 (GitHub CI checks), RB-16 (run tests and record pass/fail evidence)
**Date:** 2026-12-20
**Environment:** Python 3.12, Django 5.2.19, PostgreSQL 16, branch `feature/final-mvp`

## Result

| Check | Result |
|---|---|
| `python manage.py test` | **163 tests, all pass** (about 40 s on PostgreSQL 16) |
| `python manage.py check` | No issues |
| `python manage.py makemigrations --check --dry-run` | No changes detected |
| E2E-01 run in Chrome (supervisor on desktop, driver on a 390 px phone viewport) | **Pass**, screenshots below |
| CI | `.github/workflows/ci.yml` runs the check, the migration check, migrate + seed and the full suite on every push and pull request |

## TDD §8.1 test matrix

| Test ID | What it checks | Where it is automated |
|---|---|---|
| T-01 | Supervisor loads 20: one `LOAD +20`, day ACTIVE, balance 20 | `operations/tests/test_r1_loading.py` (`test_load_20_creates_one_entry_and_activates_the_day`, `test_supervisor_opens_and_loads_20`) |
| T-02 | 6 × 500 cents with full cash: total 3000, stock 14, cash 3000 | `operations/tests/test_sales.py` (`test_driver_posts_full_cash_sale`) |
| T-03 | Expected 15/2500, counted 14/2000: variance −1/−500, reason required, WITH_VARIANCE | `operations/tests/test_reconciliation.py` (`test_close_day_with_stock_and_cash_variance`, `test_variance_without_reason_is_rejected`) |
| T-04 | Wrong 6/$30 corrected to 5/$25: original REVERSED, +6/−5, −3000/+2500, expected 15/2500 | `operations/tests/test_corrections.py` (`test_supervisor_corrects_sale_successfully`) |
| T-05 | Driver posts to supervisor-only routes: 403, nothing added | `test_r1_loading.py` (`test_driver_posting_a_load_gets_403`), `test_e2e_views.py` (`test_driver_cannot_open_or_post_correction`, `test_driver_cannot_reconcile`, `test_audit_is_supervisor_only`) |
| T-06 | Sell 21 of 20, wrong cash, bad quantities: rejected with zero new rows | `test_e2e_views.py` (`test_oversell_is_rejected_without_rows`, `test_wrong_cash_is_rejected_without_rows`, `test_invalid_quantities_are_rejected_without_rows`), `test_sales.py` (rollback tests) |
| T-07 | Same token twice; two sales racing for the last units | `test_e2e_views.py` (`ConcurrentSaleTests`, `test_same_token_twice_posts_one_sale`), `test_r1_loading.py` (`ConcurrentLoadTests`) |
| T-08 | Full E2E-01 | `test_e2e_views.py` (`E2E01AcceptanceTest`) and the browser run below |
| T-09 | Sale after reconciliation: rejected, no new rows | `test_e2e_views.py` (E2E-01 step 5), `test_sales.py` (`test_sale_cannot_be_posted_on_closed_day`) |
| T-10 | Correct an already reversed sale, or as a driver: rejected, audit unchanged | `test_e2e_views.py` (`test_reversed_sale_cannot_be_corrected_again`, E2E-01 step 5), `test_corrections.py` |
| Recovery | A failure before commit leaves no partial Sale, Payment or movement | `test_sales.py` (`test_sale_transaction_rolls_back_if_cash_movement_fails`), `test_corrections.py` (`test_correction_rolls_back_if_replacement_receipt_fails`) |

Database rules (constraints, append-only triggers, seed and reset commands) are covered by the 59 tests in `routebook/tests/`.

## E2E-01 recorded values

| Step | Expected (PRD §6) | Observed |
|---|---|---|
| Load | +20, stock 20, cash $0 | 20 units, $0.00 |
| Driver sale | stock 14, cash $30 | 14 units, $30.00 |
| Correction | stock +20 −6 +6 −5 = 15; cash +$30 −$30 +$25 = $25; original and replacement linked | Ledger rows exactly as expected; original shown as Reversed, replacement as Posted, reason "Quantity entered incorrectly", actor supervisor_demo, timestamp recorded |
| Count without reason | Refused, day stays open | "A reason is required when stock or cash has a variance.", day still Active |
| Count with reason | counted 14/$20, variance −1/−$5, With variance, closed | Exactly as expected; expected totals unchanged (15 / $25.00) |
| Abuse | Driver correction forbidden, repeated token adds nothing, sale after close refused | 403, original sale returned, 409; row counts unchanged |

## Screenshots (browser run)

| | |
|---|---|
| Login | ![](screenshots/01-login.png) |
| Supervisor after loading 20 | ![](screenshots/02-supervisor-loaded.png) |
| Driver sale form on a phone (total and cash filled in) | ![](screenshots/03-driver-sale-form.png) |
| Driver after the 6-unit sale | ![](screenshots/04-driver-after-sale.png) |
| Correction form | ![](screenshots/05-correction-form.png) |
| Reconcile form with live variance | ![](screenshots/06-reconcile-form.png) |
| Day closed with variance | ![](screenshots/07-closed-with-variance.png) |
| Audit trail | ![](screenshots/08-audit-trail.png) |
| Supervisor dashboard | ![](screenshots/09-dashboard.png) |
| Driver opening the audit page (403) | ![](screenshots/10-driver-forbidden.png) |
