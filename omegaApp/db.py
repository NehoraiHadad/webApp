from typing import Optional, Any
from contextlib import contextmanager
import sqlite3
from sqlite3 import Row
import click
from flask import current_app, g
from flask.cli import with_appcontext


class DatabaseError(Exception):
    """Base exception class for database operations"""

    pass


class ConnectionError(DatabaseError):
    """Exception raised for database connection errors"""

    pass


def get_db():
    """Get a database connection for the current thread"""
    if "db" not in g:
        db = sqlite3.connect(
            current_app.config["DATABASE"],
            timeout=15,
            check_same_thread=False,
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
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


def execute_query(query: str, params: tuple = ()) -> Optional[list[Row]]:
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


def init_app(app: Any) -> None:
    """Register database functions with the Flask app."""
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
