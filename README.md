# RouteBook

RouteBook is a web-based van sales and distribution management system designed for small FMCG distributors.

The project focuses on managing van stock loading, sales, cash payments, and daily reconciliation.

## Technology Stack

- Python 3.12
- Django 5.2
- PostgreSQL 16 (planned)
- Django ORM
- Django Templates
- Bootstrap 5.3
- Git and GitHub
- Docker Compose (planned)

## Prerequisites

Before starting, make sure you have installed:

- Git
- Python 3.12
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

This installs Django and the project's currently declared Python dependencies.

### 5. Verify the Installation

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

### 6. Check the Django Project

Run:

```bash
python manage.py check
```

This checks the Django project configuration for common issues.

### 7. Run the Development Server

```bash
python manage.py runserver
```

Open the following address in your browser:

http://127.0.0.1:8000/

Press `CTRL + C` to stop the development server.

**Note:** The project currently uses Django's default SQLite database configuration. PostgreSQL 16 integration and Docker Compose configuration are planned for a later setup stage. Until then, the project can run locally using SQLite.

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
- Always activate the virtual environment before installing dependencies or running Django commands.
- Install dependencies from `requirements.txt`.
- Do not commit the `.venv` directory.
- Do not commit environment files such as `.env`.
- Do not commit database files or personal credentials.
- Follow the team's approved architecture and technical decisions.
- Do not introduce new dependencies without reviewing their necessity with the team.