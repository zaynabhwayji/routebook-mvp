# RouteBook

RouteBook is a web-based van sales and distribution management system designed for small FMCG distributors.

The project focuses on managing van stock loading, sales, cash payments, and daily reconciliation.

## What the MVP does

| Requirement | Who | What happens |
|---|---|---|
| **R1** Open and load a van day | Supervisor | Pick the van, driver and product, open today's day, and load the van once. A repeated load adds nothing. |
| **R2** Record a sale with full cash payment | Assigned driver | Pick the shop and quantity; the server prices it and requires the exact cash. Sale, payment, stock and cash entries are saved together or not at all. Re-sending the same form never posts twice. |
| **R4** Correct a wrong sale | Supervisor | Press **Correct** on a sale, enter the right quantity and a reason. The original stays visible as reversed, with compensating entries and a linked replacement. |
| **R3** Reconcile and close | Supervisor | Enter the counted stock and cash. RouteBook shows expected, counted and the signed variance (counted − expected), requires a reason for any difference, and closes the day as **Matched** or **With variance**. |
| Audit trail | Supervisor | Every stock and cash movement with running balance, actor and time, every correction with its reason, and the reconciliation snapshot. |

The stock and cash ledgers are append-only: PostgreSQL triggers reject any edit or delete, and balances are always the sum of the ledger.

## Technology Stack

- Python 3.12
- Django 5.2
- PostgreSQL 16.16
- Django ORM
- Django Templates
- Bootstrap 5.3
- Git and GitHub
- Docker Compose

## Prerequisites

Before starting, make sure you have installed:

- Git
- Python 3.12
- PostgreSQL 16.16
- Visual Studio Code (recommended)

Docker Desktop is optional: with it you can skip the manual PostgreSQL setup (see Quick Start with Docker).

## Quick Start with Docker

If you have Docker Desktop, you can skip installing PostgreSQL and steps 2–9 below.

1. Clone the repository (step 1).
2. Copy `.env.example` to `.env` and fill in every value (step 6), including the demo passwords.
3. Run:

```bash
docker compose up --build
```

This starts PostgreSQL 16, applies all migrations, loads the demo data and runs the server at http://127.0.0.1:8000/. Run it again any time: migrations and the seed are safe to repeat. To delete the database and start from scratch, run `docker compose down -v`.

To run the tests inside Docker:

```bash
docker compose run --rm web python manage.py test
```

## Getting Started

### 1. Clone the Repository

Open a terminal and run:

```bash
git clone https://github.com/zaynabhwayji/routebook-mvp.git
```

Navigate to the project directory:

```bash
cd routebook-mvp
```

### 2. Create a Virtual Environment

**Windows (PowerShell):**

```powershell
py -3.12 -m venv .venv
```

**macOS / Linux:**

```bash
python3.12 -m venv .venv
```

### 3. Activate the Virtual Environment

**Windows (PowerShell):**

```powershell
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux:**

```bash
source .venv/bin/activate
```

After activation, your terminal should display `(.venv)`.

### 4. Install Dependencies

Make sure your virtual environment is activated, then run:

```bash
python -m pip install -r requirements.txt
```

This installs Django, the PostgreSQL database adapter, and the project's other declared Python dependencies.

### 5. Configure PostgreSQL

Make sure PostgreSQL 16.16 is installed and running.

#### 5.1 Register the PostgreSQL Server in pgAdmin

After installing PostgreSQL, open pgAdmin 4.

If the PostgreSQL server does not already appear under **Servers**, register a new connection:

1. Right-click **Servers** in the left sidebar.
2. Select **Register → Server**.
3. Under the **General** tab, enter:
   - Name: `PostgreSQL 16`
4. Open the **Connection** tab and enter:
   - Host name/address: `localhost`
   - Port: `5432`
   - Maintenance database: `postgres`
   - Username: `postgres`
   - Password: The password configured during PostgreSQL installation.
5. Click **Save**.

**Note:** The server name in pgAdmin is just a display name. Each developer can choose a different name. The important connection settings are the host, port, username, and password.

#### 5.2 Create the Project Database

1. Expand **Servers → PostgreSQL 16**.
2. Right-click **Databases**.
3. Select **Create → Database**.
4. Enter the following database name:

```text
routebook_db
```

5. Set the owner to `postgres` (or the PostgreSQL user configured on your machine).
6. Click **Save**.

Each developer should create their own local `routebook_db` database.

### 6. Configure Environment Variables

Create a `.env` file in the project root directory (the same directory as `manage.py`).

Add the following configuration:

```env
SECRET_KEY=any-long-random-text
DEBUG=True
ALLOWED_HOSTS=localhost,127.0.0.1

DB_NAME=routebook_db
DB_USER=postgres
DB_PASSWORD=your_postgresql_password
DB_HOST=localhost
DB_PORT=5432
```

Replace `your_postgresql_password` with your own PostgreSQL password.

To load the demo data (step 9), also add:

```env
# Only "development" allows reset_routebook_demo to run
ROUTEBOOK_ENV=development

# Passwords for the demo users (choose your own)
ROUTEBOOK_DEMO_SUPERVISOR_PASSWORD=choose-a-password
ROUTEBOOK_DEMO_DRIVER_PASSWORD=choose-a-password
```

See `.env.example` for the full list of variables.

**Important:** Each developer must use their own local database credentials. Never commit or share the `.env` file.

### 7. Verify the Installation

Check the Python version:

```bash
python --version
```

Expected version:

```text
Python 3.12.x
```

Check the Django version:

```bash
python -m django --version
```

Expected version:

```text
5.2.x
```

### 8. Apply Database Migrations

Run:

```bash
python manage.py migrate
```

This creates the required Django database tables in PostgreSQL, including the RouteBook tables, the `Supervisor` and `Driver` groups, and the database triggers that keep the stock and cash ledgers append-only.

### 9. Load the Demo Data

Build the database and load the demo data with one command:

```bash
python manage.py migrate && python manage.py seed_routebook_demo
```

(In Windows PowerShell 5.1, run the two commands one after the other.)

This creates:

| Type | Value |
|---|---|
| Van | `VAN-01` |
| Product | `DAIRY-01` (Sample dairy carton, 5.00) |
| Customer | `SHOP-01` (Sample Minimarket) |
| Supervisor user | `supervisor_demo` |
| Driver user | `driver_demo` |

The demo users log in with the passwords from your `.env` file. The seed is safe to run again: it updates the same rows and never creates duplicates. It does not open a van day or load any stock.

To empty all RouteBook data and load the demo data again (development only):

```bash
python manage.py reset_routebook_demo --yes-delete-demo-data
```

This deletes data, so it refuses to run unless `ROUTEBOOK_ENV=development`, `DEBUG` is `True`, and the `--yes-delete-demo-data` flag is given.

### 10. Run the Tests

```bash
python manage.py test
```

This runs all 163 tests: database constraints and triggers (`routebook/tests`), the four services, every view, the PRD acceptance test E2E-01 (`operations/tests/test_e2e_views.py`) and the concurrency tests. GitHub Actions runs the same suite on every push and pull request (`.github/workflows/ci.yml`).

Django creates a separate test database and deletes it afterwards, so your PostgreSQL user needs permission to create databases.

### 11. Check the Django Project

Run:

```bash
python manage.py check
```

This checks the Django project configuration for common issues.

### 12. Run the Development Server

```bash
python manage.py runserver
```

Open the following address in your browser:

http://127.0.0.1:8000/

Press `CTRL + C` to stop the development server.

## Demo Walkthrough (PRD E2E-01)

Use two browsers (or one normal and one private window) so the supervisor and driver can stay logged in at the same time.

1. **Supervisor** (`supervisor_demo`): **Open new van day** → `VAN-01`, `driver_demo`, `DAIRY-01` → **Open day**. Load **20** units. The page shows 20 units and $0.00 expected cash.
2. **Driver** (`driver_demo`): the open day appears straight after login. Record a sale to `SHOP-01` of **6** units; the cash fills in as **$30.00**. The page shows 14 units and $30.00.
3. **Supervisor**: refresh the day, press **Correct** on the sale, enter **5** units, **$25.00** and the reason *Quantity entered incorrectly*. The page shows 15 units and $25.00; the original sale shows as reversed.
4. **Supervisor**: open **Audit trail** to see stock +20 −6 +6 −5 and cash +$30 −$30 +$25, with the reason, actor and time.
5. **Supervisor**: under **End of day**, enter **14** units and **$20.00**. The form shows "short by 1 unit" and "short by $5.00". Closing without a reason is refused; add *Physical count/cash shortage under review* and close. The day is **Closed · With variance** with −1 unit and −$5.00.
6. **Abuse checks**: as the driver, try to post another sale (refused, the day is closed); a driver cannot open the correction or audit pages (403).

To run the demo again, run `python manage.py reset_routebook_demo --yes-delete-demo-data` (development only).

**Note:** The project uses PostgreSQL as its database. Each developer must configure their own local PostgreSQL database and `.env` file before running database-related commands.

## Project Structure

```text
routebook-mvp/
│
├── config/
│   ├── __init__.py
│   ├── settings.py
│   ├── urls.py
│   ├── asgi.py
│   └── wsgi.py
│
├── routebook/                 # data model (owner of the schema)
│   ├── management/commands/   # seed_routebook_demo, reset_routebook_demo
│   ├── migrations/            # schema, role groups, ledger triggers
│   ├── tests/                 # constraint, trigger and command tests
│   ├── admin.py
│   ├── apps.py
│   └── models.py
│
├── operations/                # the application (R1–R4)
│   ├── services/              # open_day, load_stock, post_cash_sale, correct_sale, close_day
│   ├── templates/             # server-rendered pages (Bootstrap 5.3)
│   ├── templatetags/          # USD and signed-number formatting
│   ├── static/operations/     # stylesheet
│   ├── tests/                 # service, view, E2E-01 and concurrency tests
│   ├── forms.py
│   ├── permissions.py
│   ├── urls.py
│   └── views.py
│
├── docs/                      # reviews, contributions, test evidence
├── .github/workflows/ci.yml   # GitHub Actions: check + tests on PostgreSQL 16
├── docker/ · Dockerfile · docker-compose.yml
│
├── .env.example
├── .gitignore
├── .python-version
├── manage.py
├── requirements.txt
└── README.md
```

## Development Guidelines

- Use Python 3.12 for this project.
- Use Django 5.2.
- Use PostgreSQL 16.16 as the database.
- Always activate the virtual environment before installing dependencies or running Django commands.
- Install dependencies from `requirements.txt`.
- Keep database credentials in the local `.env` file.
- Do not commit the `.venv` directory.
- Do not commit environment files such as `.env`.
- Do not commit database files or personal credentials.
- Run database migrations after pulling changes that include new migrations.
- Follow the team's approved architecture and technical decisions.
- Do not introduce new dependencies without reviewing their necessity with the team.