#!/bin/sh
# Runs every time the web container starts:
#   1. apply migrations (tables, role groups, ledger triggers)
#   2. load the demo data (safe to repeat: it never creates duplicates)
#   3. start the command given by CMD (the development server)
set -e

python manage.py migrate --noinput
python manage.py seed_routebook_demo

exec "$@"
