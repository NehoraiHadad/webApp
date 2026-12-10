"""Run with python -m omegaApp.migrations.migrate_to_employee_number."""

from omegaApp import create_app
from omegaApp.db import init_db

if __name__ == "__main__":
    with create_app().app_context():
        init_db()
