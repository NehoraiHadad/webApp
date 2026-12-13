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


def add_columns(db, table, declarations):
    existing = columns(db, table)
    for name, declaration in declarations.items():
        if name not in existing:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


def apply_statements(db, script):
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ""
    if statement.strip():
        raise sqlite3.OperationalError("Incomplete migration statement")


def baseline(db, schema):
    migrate_members(db)
    if columns(db, "automations"):
        add_columns(
            db,
            "automations",
            {
                "force_direct_upgrade": "INTEGER DEFAULT 0",
                "intermediate_version": "TEXT DEFAULT ''",
            },
        )
    apply_statements(db, schema)
    db.execute("DELETE FROM workload_history")
    db.execute("""
        INSERT INTO workload_history(member_id, month, duty_count, last_duty_date)
        SELECT member_id, substr(date, 1, 7), count(*), max(date)
        FROM duty_assignments GROUP BY member_id, substr(date, 1, 7)
    """)


def integration_tracking(db, _schema):
    add_columns(
        db,
        "automations",
        {
            "plan_json": "TEXT",
            "plan_fingerprint": "TEXT",
            "plan_expires_at": "INTEGER",
            "approved_by": "TEXT",
            "attempt": "INTEGER NOT NULL DEFAULT 0",
            "phase": "TEXT",
            "heartbeat_at": "INTEGER",
            "maintenance_ack_by": "TEXT",
        },
    )
    add_columns(
        db,
        "issues",
        {
            "jira_issue_id": "TEXT",
            "jira_remote_updated": "TEXT",
            "jira_synced_at": "TEXT",
        },
    )
    add_columns(
        db,
        "jira_creations",
        {
            "state": "TEXT NOT NULL DEFAULT 'unknown'",
            "error_code": "TEXT",
            "retry_at": "INTEGER",
            "updated_at": "TEXT",
            "payload": "TEXT NOT NULL DEFAULT '{}'",
        },
    )
    add_columns(
        db,
        "panels",
        {
            "capacity": "INTEGER CHECK (capacity >= 0)",
            "raw_location": "TEXT",
            "last_seen_at": "TEXT",
            "inventory_missing": "INTEGER NOT NULL DEFAULT 0",
            "inventory_scope": "TEXT",
        },
    )
    add_columns(
        db,
        "panel_sync",
        {
            "expected": "TEXT NOT NULL DEFAULT '{}'",
            "attempts": "INTEGER NOT NULL DEFAULT 0",
            "next_attempt_at": "INTEGER NOT NULL DEFAULT 0",
            "last_error": "TEXT",
            "state": "TEXT NOT NULL DEFAULT 'pending'",
        },
    )
    apply_statements(
        db,
        """
        CREATE TABLE IF NOT EXISTS worker_heartbeats (
            worker TEXT PRIMARY KEY, last_seen_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS automation_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            instance_id TEXT NOT NULL REFERENCES automations(instance_id),
            attempt INTEGER NOT NULL DEFAULT 0,
            phase TEXT NOT NULL,
            message TEXT NOT NULL,
            actor TEXT,
            created_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_automation_events_job
            ON automation_events(instance_id, id);
        CREATE INDEX IF NOT EXISTS idx_automations_status_created
            ON automations(status, created_at);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_issues_jira_issue_id
            ON issues(jira_issue_id) WHERE jira_issue_id IS NOT NULL;
        CREATE TABLE IF NOT EXISTS jira_backoff (
            scope TEXT PRIMARY KEY, retry_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS jira_sync_checkpoints (
            scope TEXT PRIMARY KEY, updated TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS jira_transitions (
            issue_id INTEGER PRIMARY KEY REFERENCES issues(id),
            request_id TEXT UNIQUE NOT NULL,
            transition_id TEXT NOT NULL,
            expected_updated TEXT NOT NULL,
            target_status TEXT NOT NULL,
            state TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS inventory_batch_items (
            batch_id TEXT NOT NULL,
            owner TEXT NOT NULL,
            server_id TEXT NOT NULL,
            action TEXT NOT NULL,
            status TEXT NOT NULL,
            result_json TEXT,
            payload_json TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (batch_id, server_id)
        );
        CREATE INDEX IF NOT EXISTS idx_inventory_batch_owner
            ON inventory_batch_items(owner, batch_id);
        CREATE INDEX IF NOT EXISTS idx_inventory_batch_due
            ON inventory_batch_items(status, created_at);
        CREATE TABLE IF NOT EXISTS panel_generation (
            id INTEGER PRIMARY KEY CHECK (id = 1), revision INTEGER NOT NULL
        );
        INSERT OR IGNORE INTO panel_generation(id, revision) VALUES (1, 0);
        CREATE TABLE IF NOT EXISTS panel_import_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            finished_at TEXT, scope TEXT, coverage TEXT, asset_count INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_panel_sync_due
            ON panel_sync(state, next_attempt_at);
        CREATE TABLE IF NOT EXISTS roster_settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        INSERT OR IGNORE INTO roster_settings(key, value)
            VALUES ('calendar_id', lower(hex(randomblob(16))));
        CREATE TABLE IF NOT EXISTS chat_requests (
            owner TEXT NOT NULL,
            conversation TEXT NOT NULL,
            request_id TEXT NOT NULL,
            fingerprint TEXT NOT NULL,
            response TEXT,
            created_at INTEGER NOT NULL,
            PRIMARY KEY (owner, conversation, request_id)
        );
        CREATE INDEX IF NOT EXISTS idx_chat_requests_created ON chat_requests(created_at);
        CREATE INDEX IF NOT EXISTS idx_chat_sessions_updated ON chat_sessions(updated_at);
    """,
    )

    for table in ("panels", "panel_sync"):
        for action in ("insert", "update", "delete"):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_generation_{action}
                AFTER {action.upper()} ON {table}
                BEGIN UPDATE panel_generation SET revision=revision+1 WHERE id=1; END""")


def firmware_delivery(db, _schema):
    apply_statements(
        db,
        """
        CREATE TABLE IF NOT EXISTS firmware_sync (
            instance_id TEXT PRIMARY KEY REFERENCES automations(instance_id),
            serial TEXT NOT NULL COLLATE NOCASE,
            component TEXT NOT NULL,
            property_name TEXT NOT NULL,
            destination TEXT NOT NULL,
            source_version TEXT NOT NULL,
            version TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            next_attempt INTEGER NOT NULL DEFAULT 0,
            asset_id TEXT,
            updated_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_context_issues
            ON issues(trim(serial_number) COLLATE NOCASE, created_at DESC, id DESC)
            WHERE status IN ('open','in_progress');
        CREATE INDEX IF NOT EXISTS idx_context_jobs
            ON automations(user_id,trim(serial_number) COLLATE NOCASE,created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_firmware_sync_due
            ON firmware_sync(status, next_attempt);
        CREATE INDEX IF NOT EXISTS idx_firmware_sync_device
            ON firmware_sync(serial, component);
        """,
    )


def linked_operations(db, schema):
    from ..asset_registry import migrate as asset_registry
    from ..modules.event_engine import migrate as event_engine
    from ..routes.asset_detail import migrate as asset_detail
    from ..routes.campaigns import migrate as campaigns
    from ..routes.handoff import migrate as handoff

    asset_registry(db, schema)
    asset_detail(db, schema)
    handoff(db, schema)
    campaigns(db, schema)
    event_engine(db, schema)


def parallel_campaigns(db, _schema):
    # Keep every existing campaign serial, including already approved waves.
    add_columns(
        db,
        "upgrade_campaigns",
        {
            "mode": "TEXT NOT NULL DEFAULT 'serial' CHECK(mode IN ('serial','parallel','auto'))",
            "parallel_limit": "INTEGER NOT NULL DEFAULT 1 CHECK(parallel_limit BETWEEN 1 AND 20)",
            "cooldown": "INTEGER NOT NULL DEFAULT 0 CHECK(cooldown BETWEEN 0 AND 1440)",
            "reason": "TEXT NOT NULL DEFAULT ''",
            "pending_token": "TEXT",
            "endorsed_by": "TEXT",
            "endorsed_token": "TEXT",
        },
    )
    add_columns(
        db,
        "campaign_jobs",
        {
            "wave_no": "INTEGER NOT NULL DEFAULT 0",
            "approved_evidence": "TEXT",
            "finished_at": "INTEGER",
        },
    )
    apply_statements(
        db,
        """
        UPDATE campaign_jobs SET wave_no=1+(position-1)/(
            SELECT wave_size FROM upgrade_campaigns WHERE id=campaign_jobs.campaign_id
        ) WHERE position>0;
        CREATE INDEX IF NOT EXISTS idx_campaign_wave ON campaign_jobs(campaign_id,wave_no,position);
        CREATE TRIGGER IF NOT EXISTS campaign_finish AFTER UPDATE OF status ON automations
        WHEN NEW.status='completed' AND OLD.status<>'completed' BEGIN
            UPDATE campaign_jobs SET finished_at=unixepoch() WHERE instance_id=NEW.instance_id;
        END;
        """,
    )


def work_orders(db, schema):
    from ..work.store import migrate

    migrate(db, schema)


def work_verification(db, _schema):
    apply_statements(
        db,
        """
        CREATE TABLE IF NOT EXISTS work_checks (
            item_id INTEGER PRIMARY KEY REFERENCES work_items(id),
            kind TEXT NOT NULL, label TEXT NOT NULL, definition TEXT NOT NULL,
            prerequisite INTEGER REFERENCES work_items(id),
            state TEXT NOT NULL, request_id TEXT NOT NULL, requested_at INTEGER NOT NULL,
            due_at INTEGER, observed_at INTEGER, message TEXT NOT NULL DEFAULT '',
            binding TEXT NOT NULL, actor TEXT NOT NULL,
            CHECK(prerequisite IS NULL OR prerequisite < item_id)
        );
        CREATE TABLE IF NOT EXISTS work_evidence (
            id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES work_items(id),
            kind TEXT NOT NULL, request_id TEXT NOT NULL, actor TEXT NOT NULL,
            state TEXT NOT NULL, message TEXT NOT NULL, observed_at INTEGER,
            binding TEXT NOT NULL, definition TEXT NOT NULL,
            recorded_at INTEGER NOT NULL DEFAULT (unixepoch())
        );
        CREATE INDEX IF NOT EXISTS work_evidence_item ON work_evidence(item_id,id);
        CREATE TABLE IF NOT EXISTS work_templates (
            name TEXT PRIMARY KEY COLLATE NOCASE, steps TEXT NOT NULL, actor TEXT NOT NULL,
            created_at INTEGER NOT NULL DEFAULT (unixepoch())
        );
    """,
    )


MIGRATIONS = (
    baseline,
    integration_tracking,
    firmware_delivery,
    linked_operations,
    parallel_campaigns,
    work_orders,
    work_verification,
)
SCHEMA_VERSION = len(MIGRATIONS)


def apply_schema(db, schema):
    # SQLite requires foreign keys disabled outside the transaction for a table rebuild.
    db.execute("PRAGMA foreign_keys=OFF")
    try:
        db.execute("BEGIN IMMEDIATE")
        installed = db.execute("PRAGMA user_version").fetchone()[0]
        if not 0 <= installed <= SCHEMA_VERSION:
            raise sqlite3.OperationalError(
                f"Unsupported database schema version {installed}"
            )
        for version in range(installed + 1, SCHEMA_VERSION + 1):
            MIGRATIONS[version - 1](db, schema)
            db.execute(f"PRAGMA user_version={version}")
        if (
            installed < SCHEMA_VERSION
            and db.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise sqlite3.IntegrityError("Repair orphaned records before upgrading")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.execute("PRAGMA foreign_keys=ON")
