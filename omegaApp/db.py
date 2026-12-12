import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from sqlite3 import Row
from typing import Any

import click
from flask import current_app, g
from flask.cli import with_appcontext


class DatabaseError(Exception):
    """Base exception class for database operations"""


class ConnectionError(DatabaseError):
    """Exception raised for database connection errors"""


def get_db():
    """Get a database connection for the current thread"""
    if "db" not in g:
        db = sqlite3.connect(
            current_app.config["DATABASE"],
            timeout=15,
            check_same_thread=False,
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
        from .modules.event_engine import install_functions

        install_functions(db)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        g.db = db
    return g.db


@contextmanager
def get_db_connection():
    """Context manager for database connections."""
    yield get_db()


def close_db(e=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    """Initialize the database with schema"""
    db = get_db()

    from .migrations.upgrade import apply_schema

    with current_app.open_resource("schema.sql") as schema:
        apply_schema(db, schema.read().decode("utf-8"))


@click.command("init-db")
@with_appcontext
def init_db_command():
    """Create or upgrade the database while preserving existing records."""
    init_db()
    click.echo("Initialized the database.")


def execute_query(query: str, params: tuple = ()) -> list[Row] | None:
    """Execute a database query with error handling."""
    try:
        with get_db_connection() as db:
            cursor = db.execute(query, params)
            return cursor.fetchall()
    except sqlite3.Error as e:
        current_app.logger.error(f"Database query error: {e}")
        raise DatabaseError(f"Query execution failed: {e}")


def execute_write_query(query: str, params: tuple = ()) -> Any:
    """Execute a write query (INSERT/UPDATE/DELETE) with error handling."""
    try:
        with get_db_connection() as db:
            with db:
                cursor = db.execute(query, params)
            return cursor.lastrowid
    except sqlite3.Error as e:
        current_app.logger.error(f"Database write error: {e}")
        raise DatabaseError(f"Write operation failed: {e}")


@click.command("backup-db")
@click.argument("destination", type=click.Path(path_type=Path, dir_okay=False))
@with_appcontext
def backup_db(destination):
    """Create a consistent SQLite backup at a new path."""
    source = Path(current_app.config["DATABASE"])
    if not source.is_file():
        raise click.ClickException("The configured database does not exist")
    try:
        os.close(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except OSError as exc:
        raise click.ClickException(str(exc)) from exc
    try:
        with closing(sqlite3.connect(destination)) as target:
            get_db().backup(target)
            if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("Backup did not pass quick_check")
    except (OSError, sqlite3.Error) as exc:
        destination.unlink(missing_ok=True)
        raise click.ClickException("Database backup failed") from exc
    click.echo(f"Database backed up to {destination}.")


def init_app(app: Any) -> None:
    """Register database functions with the Flask app."""
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
    app.cli.add_command(backup_db)
