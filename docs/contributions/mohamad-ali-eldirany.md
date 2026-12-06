# Contribution: Mohamad Ali Eldirany (Database)

**Role:** Database owner: data model, PostgreSQL schema, migrations and demo data
**Sprint:** 02
**Jira write-up task:** RB-41 (under RB-39)

## Summary

I reviewed the ERD and ledger model from the TDD and turned it into a PostgreSQL 16 schema. The database itself enforces the ledger rules: it rejects invalid rows, keeps stock and cash movements append-only, and allows one load per van day so R1's repeated load cannot add stock twice. I also added a demo seed and a one-command setup, so every teammate can build the same database from scratch.

## Work completed

| Jira | Task | Status | Evidence |
|---|---|---|---|
| RB-10 (RB-11–13) | Review the ERD and ledger model and list the issues | Done | [ERD & Ledger Review](../database/ERD_Ledger_Review.md): 5 blocking items (A1–A5), 8 database rules (B1–B8), 7 clarifications (C1–C7), 4 setup findings (D1–D4), and the outcome of each |
| RB-15 (RB-16–20) | PostgreSQL schema and Django migrations | In review | [PR #1](https://github.com/zaynabhwayji/routebook-mvp/pull/1), commits [5ca7fbc](https://github.com/zaynabhwayji/routebook-mvp/commit/5ca7fbc2ef9b9eeda69ebaf090ccd4355ac152f9), [5807454](https://github.com/zaynabhwayji/routebook-mvp/commit/58074547cfd020432bef06ffc9485eb4b41403b4), [36dd351](https://github.com/zaynabhwayji/routebook-mvp/commit/36dd351fce7323c533f6f32f7aa4ff3c79de9fef), [a48a83f](https://github.com/zaynabhwayji/routebook-mvp/commit/a48a83fdbbcd6627725b32ac8cc2714ba31fefc3) |
| RB-21 (RB-22–25) | Seed data and one-command build | In review | [PR #1](https://github.com/zaynabhwayji/routebook-mvp/pull/1), commits [f325700](https://github.com/zaynabhwayji/routebook-mvp/commit/f32570057037664d75dca1b4c8469f95cca92d9b), [8806a8a](https://github.com/zaynabhwayji/routebook-mvp/commit/8806a8a496495cfef02757bb4b737a5df1ade5f7) |

## What was built

- **10 tables** in the `routebook` app: `Product`, `Customer`, `Van`, `VanDay`, `Sale`, `Payment`, `StockMovement`, `CashMovement`, `Correction`, `Reconciliation`. They use UUID primary keys, integer cents for money, and `PROTECT` on every foreign key.
- **Database constraints:**
  - a movement's sign must match its kind
  - one `LOAD` per day (R1 idempotency)
  - one open day per van
  - sale total = quantity × price
  - variance = counted − expected
  - a variance needs a reason
  - `closed_at` is set exactly when the day is closed
- **Append-only ledger** (migration 0003): PostgreSQL triggers reject UPDATE and DELETE on movements, payments, corrections and reconciliations. A sale may only change from POSTED to REVERSED.
- **Roles** (migration 0002): `Supervisor` and `Driver` groups exist in every database.
- **Demo data:** `seed_routebook_demo` creates `VAN-01`, `DAIRY-01` ($5.00), `SHOP-01`, `supervisor_demo` and `driver_demo`. It's safe to run again. `reset_routebook_demo` is development-only.
- **One command:** `docker compose up --build` starts PostgreSQL 16, runs the migrations, seeds the data and starts the server.

## Verification

- **59 automated tests** in `routebook/tests/` pass against PostgreSQL 16. They cover every constraint, the append-only triggers, and the seed and reset commands.
- `makemigrations --check` reports no missing migrations.
- The Compose build was tested on an empty database: all migrations applied, the demo data loaded, and the server answered.
- Migration 0005 was tested on a database that already had a payment: it filled in the actor and turned the append-only trigger back on.

## Open items handed to the team

- **A4:** Cancelling a sale without a replacement is a team decision (RB-29).
- **A2:** Returning 409 for a repeated load with a different quantity belongs in the backend `load_stock()` service (RB-31).
- **D1:** `SECRET_KEY` should be read from `.env` and rotated (backend).
- **PR #1** needs a teammate's review before it's merged.

## Notes

This work was prepared with AI assistance (Claude Code). I reviewed the design decisions, and the tests above verified the results.
