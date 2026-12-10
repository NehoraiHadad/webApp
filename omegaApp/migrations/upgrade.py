"""Transactional upgrades shared by the Flask CLI and the legacy entry point."""

import sqlite3


def columns(db, table):
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def migrate_members(db):
    old = columns(db, "team_members")
    if not old:
        return
    if "employee_number" in old:
        if "color" not in old:
            db.execute(
                "ALTER TABLE team_members ADD COLUMN color TEXT DEFAULT '#3498db'"
            )
        return
    db.execute("""CREATE TABLE migrated_members (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        employee_number TEXT UNIQUE NOT NULL, color TEXT DEFAULT '#3498db',
        status TEXT DEFAULT 'active', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    if "email" in old:
        db.execute("ALTER TABLE migrated_members ADD COLUMN email TEXT")
    shared = [
        field
        for field in (
            "id",
            "name",
            "email",
            "color",
            "status",
            "created_at",
            "updated_at",
        )
        if field in old
    ]
    fields = ", ".join(shared)
    db.execute(f"""INSERT INTO migrated_members ({fields}, employee_number)
                   SELECT {fields}, 'TEMP_' || id FROM team_members""")
    db.execute("DROP TABLE team_members")
    db.execute("ALTER TABLE migrated_members RENAME TO team_members")


def apply_schema(db, schema):
    # SQLite requires foreign keys disabled outside the transaction for a table rebuild.
    db.execute("PRAGMA foreign_keys=OFF")
    try:
        db.execute("BEGIN IMMEDIATE")
        migrate_members(db)
        old = columns(db, "automations")
        for name, declaration in (
            ("force_direct_upgrade", "INTEGER DEFAULT 0"),
            ("intermediate_version", "TEXT DEFAULT ''"),
        ):
            if old and name not in old:
                db.execute(f"ALTER TABLE automations ADD COLUMN {name} {declaration}")
        statement = ""
        for line in schema.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                db.execute(statement)
                statement = ""
        # Legacy counters are retained for compatibility with reporting clients.
        db.execute("DELETE FROM workload_history")
        db.execute("""INSERT INTO workload_history(member_id,month,duty_count,last_duty_date)
            SELECT member_id,substr(date,1,7),count(*),max(date)
            FROM duty_assignments GROUP BY member_id,substr(date,1,7)""")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise sqlite3.IntegrityError("Repair orphaned records before upgrading")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.execute("PRAGMA foreign_keys=ON")
