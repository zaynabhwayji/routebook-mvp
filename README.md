# RouteBook

RouteBook is a web-based van sales and distribution management system designed for small FMCG distributors.

The project focuses on managing van stock loading, sales, cash payments, and daily reconciliation.

## Technology Stack

- Python 3.12
- Django 5.2
- PostgreSQL 16.16
- Django ORM
- Django Templates
- Bootstrap 5.3
- Git and GitHub
- Docker Compose (planned)

## Prerequisites

Before starting, make sure you have installed:

- Git
- Python 3.12
- PostgreSQL 16.16
- Visual Studio Code (recommended)

Docker will be required when the team completes the Docker Compose configuration.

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
DB_NAME=routebook_db
DB_USER=postgres
DB_PASSWORD=your_postgresql_password
DB_HOST=localhost
DB_PORT=5432
```

Replace `your_postgresql_password` with your own PostgreSQL password.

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

This creates the required Django database tables in PostgreSQL.

### 9. Check the Django Project

Run:

```bash
python manage.py check
```

This checks the Django project configuration for common issues.

### 10. Run the Development Server

```bash
python manage.py runserver
```

Open the following address in your browser:

http://127.0.0.1:8000/

Press `CTRL + C` to stop the development server.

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