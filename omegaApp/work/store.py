"""Durable identities, verified common state, pending writes and an audit trail."""

import json
import time
from uuid import uuid4


def migrate(db, _schema):
    from ..migrations.upgrade import apply_statements

    apply_statements(
        db,
        """
    CREATE TABLE IF NOT EXISTS work_items(
        id INTEGER PRIMARY KEY, token TEXT NOT NULL UNIQUE,
        parent_id INTEGER REFERENCES work_items(id),
        jira_id TEXT UNIQUE, dcim_id TEXT UNIQUE,
        jira_key TEXT NOT NULL DEFAULT '', dcim_key TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
        assignee TEXT NOT NULL DEFAULT '', serial TEXT NOT NULL DEFAULT '',
        state TEXT NOT NULL DEFAULT 'pending', message TEXT NOT NULL DEFAULT '',
        plan_origin TEXT, baseline TEXT, jira_snapshot TEXT, dcim_snapshot TEXT,
        intent TEXT, resolution TEXT, revision INTEGER NOT NULL DEFAULT 1,
        updated_at INTEGER NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX IF NOT EXISTS work_parent ON work_items(parent_id);
    CREATE TABLE IF NOT EXISTS work_events(
        id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES work_items(id),
        actor TEXT NOT NULL, message TEXT NOT NULL, created_at INTEGER NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX IF NOT EXISTS work_history ON work_events(item_id,id);
    CREATE TABLE IF NOT EXISTS work_control(
        id INTEGER PRIMARY KEY CHECK(id=1), site TEXT, requested INTEGER DEFAULT 0,
        requested_by TEXT, finished_at INTEGER, message TEXT
    );
    INSERT OR IGNORE INTO work_control(id) VALUES(1);
    """,
    )


def encode(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def get(db, item_id):
    return db.execute("SELECT * FROM work_items WHERE id=?", (item_id,)).fetchone()


def event(db, item_id, message, actor="worker"):
    db.execute(
        "INSERT INTO work_events(item_id,actor,message) VALUES(?,?,?)",
        (item_id, actor, message),
    )


def insert(db, *, title, token=None, **fields):
    values = dict(title=title, token=token or "ow-" + uuid4().hex, **fields)
    return db.execute(
        f"INSERT INTO work_items({','.join(values)}) VALUES ({','.join('?' for _ in values)})",
        tuple(values.values()),
    ).lastrowid


def change(db, item_id, *, actor="worker", audit=None, **fields):
    row = get(db, item_id)
    updated = {k: v for k, v in fields.items() if row[k] != v}
    if updated:
        assignments = ",".join(f"{k}=?" for k in updated)
        db.execute(
            f"UPDATE work_items SET {assignments},revision=revision+1,updated_at=? WHERE id=?",
            (*updated.values(), int(time.time()), item_id),
        )
        event(
            db, item_id, audit or fields.get("message") or "פרטי המשימה עודכנו", actor
        )


def request_sync(db, actor):
    db.execute(
        "UPDATE work_control SET requested=1,requested_by=? WHERE id=1", (actor,)
    )


def active(db, serial):
    return db.execute(
        """SELECT 1 FROM assets a WHERE serial=? AND status='active'
            AND COALESCE((SELECT state FROM asset_lifecycle WHERE asset_id=a.asset_id
            ORDER BY revision DESC LIMIT 1),'')!='retired'""",
        (serial,),
    ).fetchone()
