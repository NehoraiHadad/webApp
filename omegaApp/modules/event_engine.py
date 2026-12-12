"""Transactional local audit records and opt-in actions on domain transitions."""

from flask import current_app, g, has_app_context

from ..security import permissions_for

RULES = {
    "failure": "שדרוג שנכשל או דורש בדיקת מפעיל",
    "approval": "נדרש אישור תחזוקה או אתחול ידני",
    "delivery": "כשל בסנכרון עם DCIM או Jira",
    "capacity": "תפוסת פאנל הגיעה ל־90% ומעלה",
    "missing": "שרת שחסר במלאי או בהשוואה ל־DCIM",
    "urgent": "תקלה בעדיפות גבוהה",
}


def _panel_full(remaining, destination, capacity):
    from ..panel_ports import port_measurement

    if not isinstance(capacity, int) or capacity <= 0:
        return False
    counts, quality = port_measurement(
        {
            "how_many_ports_remain": remaining,
            "destination": destination,
            "capacity": capacity,
        }
    )
    return quality == "measured" and sum(counts.values()) * 10 <= capacity


def _may_create(owner):
    if not has_app_context():
        return False
    account = current_app.config["ACCOUNTS"].get(owner)
    return bool(account and "issues.edit" in permissions_for(account))


def install_functions(db):
    """Isolate request-local attribution and policy from portable SQLite tables."""
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='domain_events'"
    ).fetchone():
        return
    db.create_function(
        "event_actor",
        0,
        lambda: g.get("username", "system") if has_app_context() else "system",
    )
    db.create_function("event_may_create", 1, _may_create)
    db.create_function("event_panel_full", 3, _panel_full, deterministic=True)
    # TEMP triggers allow offline SQLite clients to use the database without
    # application functions. Every application connection installs its own.
    db.execute("""CREATE TEMP TRIGGER IF NOT EXISTS audit_actor AFTER INSERT ON main.domain_events
        BEGIN UPDATE domain_events SET actor=event_actor() WHERE id=NEW.id; END""")
    db.execute("""CREATE TEMP TRIGGER IF NOT EXISTS local_failure_issue AFTER INSERT ON main.domain_events
        WHEN NEW.rule='failure'
          AND EXISTS (SELECT 1 FROM event_settings WHERE owner=NEW.owner AND auto_issue=1)
          AND event_may_create(NEW.owner)
          AND NOT EXISTS (SELECT 1 FROM event_incidents WHERE job=NEW.entity_id)
        BEGIN
            INSERT INTO issues(server_name,serial_number,location,description,priority,created_by)
              SELECT server_name,serial_number,'','שדרוג קושחה דורש בדיקת מפעיל. חבילה ' || data,
                     'high',user_id FROM automations WHERE instance_id=NEW.entity_id;
            INSERT INTO event_incidents(job,issue_id) VALUES(NEW.entity_id,last_insert_rowid());
        END""")
    for action in ("INSERT", "UPDATE OF capacity,how_many_ports_remain,destination"):
        condition = (
            "event_panel_full(NEW.how_many_ports_remain,NEW.destination,NEW.capacity)"
        )
        if action.startswith("UPDATE"):
            condition += " AND NOT event_panel_full(OLD.how_many_ports_remain,OLD.destination,OLD.capacity)"
        db.execute(f"""CREATE TEMP TRIGGER IF NOT EXISTS panel_threshold_{action.split()[0]}
            AFTER {action} ON main.panels WHEN {condition}
            BEGIN
              INSERT INTO domain_events(area,entity_id,subject,state,rule)
              VALUES('panels',NEW.id,coalesce(NEW.name,NEW.dcim_id,NEW.id),'capacity','capacity');
            END""")


def migrate(db, _schema):
    from ..migrations.upgrade import apply_statements

    apply_statements(
        db,
        """
        CREATE TABLE IF NOT EXISTS domain_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            area TEXT NOT NULL, entity_id TEXT NOT NULL, owner TEXT,
            subject TEXT, previous TEXT, state TEXT, rule TEXT,
            actor TEXT NOT NULL DEFAULT 'system',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS event_scope ON domain_events(owner,id DESC);
        CREATE INDEX IF NOT EXISTS event_rule ON domain_events(rule,owner,id DESC) WHERE rule IS NOT NULL;
        CREATE TABLE IF NOT EXISTS event_settings (
            owner TEXT PRIMARY KEY, rules TEXT NOT NULL, auto_issue INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS event_incidents (
            job TEXT PRIMARY KEY, issue_id INTEGER UNIQUE NOT NULL REFERENCES issues(id)
        );
        CREATE TABLE IF NOT EXISTS event_reads (
            owner TEXT NOT NULL, event_id INTEGER NOT NULL REFERENCES domain_events(id) ON DELETE CASCADE,
            PRIMARY KEY(owner,event_id)
        );
        CREATE TRIGGER IF NOT EXISTS campaign_created AFTER INSERT ON upgrade_campaigns BEGIN
            INSERT INTO domain_events(area,entity_id,owner,subject,state)
            VALUES('campaigns',NEW.id,NEW.owner,NEW.name,'created');
        END;
        CREATE TRIGGER IF NOT EXISTS campaign_stopped AFTER UPDATE OF canceled ON upgrade_campaigns
        WHEN OLD.canceled=0 AND NEW.canceled=1 BEGIN
            INSERT INTO domain_events(area,entity_id,owner,subject,state)
            VALUES('campaigns',NEW.id,NEW.owner,NEW.name,'stopped');
        END;
        CREATE TRIGGER IF NOT EXISTS shift_noted AFTER INSERT ON shift_notes BEGIN
            INSERT INTO domain_events(area,entity_id,subject,state)
            VALUES('handoff',NEW.shift_date,NEW.shift_date,'created');
        END;
        CREATE TRIGGER IF NOT EXISTS issue_open AFTER INSERT ON issues BEGIN
            INSERT INTO domain_events(area,entity_id,subject,state,rule)
            VALUES('issues',NEW.id,NEW.server_name,'created',CASE WHEN NEW.priority='high' THEN 'urgent' END);
        END;
        CREATE TRIGGER IF NOT EXISTS issue_changed AFTER UPDATE ON issues
        WHEN NEW.status IS NOT OLD.status OR NEW.priority IS NOT OLD.priority
             OR NEW.jira_task_id IS NOT OLD.jira_task_id OR NEW.description IS NOT OLD.description
             OR NEW.serial_number IS NOT OLD.serial_number OR NEW.server_name IS NOT OLD.server_name
        BEGIN
            INSERT INTO domain_events(area,entity_id,subject,previous,state,rule)
            VALUES('issues',NEW.id,NEW.server_name,
               CASE WHEN NEW.status IS NOT OLD.status THEN OLD.status
                    WHEN NEW.priority IS NOT OLD.priority THEN OLD.priority END,
               CASE WHEN NEW.status IS NOT OLD.status THEN NEW.status
                    WHEN NEW.priority IS NOT OLD.priority THEN NEW.priority
                    WHEN NEW.jira_task_id IS NOT OLD.jira_task_id THEN 'linked' ELSE 'edited' END,
               CASE WHEN NEW.priority='high' AND NEW.status!='resolved' AND
                    (OLD.priority IS NOT 'high' OR OLD.status='resolved') THEN 'urgent' END);
        END;
        CREATE TRIGGER IF NOT EXISTS jira_problem AFTER UPDATE OF state ON jira_creations
        WHEN NEW.state IN ('unknown','rejected') AND NEW.state IS NOT OLD.state BEGIN
            INSERT INTO domain_events(area,entity_id,subject,previous,state,rule)
            SELECT 'issues',NEW.issue_id,server_name,OLD.state,NEW.state,'delivery'
              FROM issues WHERE id=NEW.issue_id;
        END;
        CREATE TRIGGER IF NOT EXISTS upgrade_created AFTER INSERT ON automations BEGIN
            INSERT INTO domain_events(area,entity_id,owner,subject,state)
            VALUES('upgrades',NEW.instance_id,NEW.user_id,NEW.server_name,NEW.status);
        END;
        CREATE TRIGGER IF NOT EXISTS upgrade_changed AFTER UPDATE OF status ON automations
        WHEN OLD.status IS NOT NEW.status BEGIN
            INSERT INTO domain_events(area,entity_id,owner,subject,previous,state,rule)
            VALUES('upgrades',NEW.instance_id,NEW.user_id,NEW.server_name,OLD.status,NEW.status,
                CASE WHEN NEW.status IN ('failed','recovery_required') THEN 'failure' END);
        END;
        CREATE TRIGGER IF NOT EXISTS maintenance_event AFTER INSERT ON automation_events
        WHEN NEW.phase IN ('awaiting_ack','dell_waiting_reset','acknowledged') BEGIN
            INSERT INTO domain_events(area,entity_id,owner,subject,state,rule)
            SELECT 'upgrades',NEW.instance_id,user_id,server_name,NEW.phase,
              CASE WHEN NEW.phase!='acknowledged' THEN 'approval' END
            FROM automations WHERE instance_id=NEW.instance_id;
        END;
        CREATE TRIGGER IF NOT EXISTS delivery_changed AFTER UPDATE OF status ON firmware_sync
        WHEN OLD.status IS NOT NEW.status BEGIN
            INSERT INTO domain_events(area,entity_id,owner,subject,previous,state,rule)
            SELECT 'sync',NEW.instance_id,user_id,NEW.serial,OLD.status,NEW.status,
              CASE WHEN NEW.status IN ('conflict','failed') THEN 'delivery' END
            FROM automations WHERE instance_id=NEW.instance_id;
        END;
        CREATE TRIGGER IF NOT EXISTS panel_sync_changed AFTER UPDATE OF state ON panel_sync
        WHEN OLD.state IS NOT NEW.state AND NEW.state IN ('conflict','terminal') BEGIN
            INSERT INTO domain_events(area,entity_id,subject,previous,state,rule)
            VALUES('panels',NEW.panel_id,NEW.panel_id,OLD.state,NEW.state,'delivery');
        END;
        CREATE TRIGGER IF NOT EXISTS panel_changed AFTER UPDATE ON panels
        WHEN NEW.how_many_ports_remain IS NOT OLD.how_many_ports_remain OR NEW.status IS NOT OLD.status
             OR NEW.capacity IS NOT OLD.capacity OR NEW.inventory_missing IS NOT OLD.inventory_missing BEGIN
            INSERT INTO domain_events(area,entity_id,subject,state)
            VALUES('panels',NEW.id,coalesce(NEW.name,NEW.dcim_id,NEW.id),'edited');
        END;
        CREATE TRIGGER IF NOT EXISTS asset_changed AFTER INSERT ON asset_history BEGIN
            INSERT INTO domain_events(area,entity_id,subject,previous,state,rule)
            SELECT 'assets',NEW.asset_id,serial,
              json_extract(NEW.changes,'$.status.old'),
              CASE WHEN json_type(NEW.changes,'$.serial') IS NOT NULL THEN 'created'
                   ELSE coalesce(json_extract(NEW.changes,'$.status.new'),'edited') END,
              CASE WHEN json_extract(NEW.changes,'$.status.new')='missing' THEN 'missing' END
            FROM assets WHERE asset_id=NEW.asset_id;
        END;
        CREATE TRIGGER IF NOT EXISTS lifecycle_changed AFTER INSERT ON asset_lifecycle BEGIN
            INSERT INTO domain_events(area,entity_id,subject,previous,state)
            SELECT 'assets',NEW.asset_id,a.serial,l.state,NEW.state
            FROM assets a LEFT JOIN asset_lifecycle l
             ON l.asset_id=a.asset_id AND l.revision=NEW.revision-1
            WHERE a.asset_id=NEW.asset_id;
        END;
        CREATE TRIGGER IF NOT EXISTS inventory_changed AFTER UPDATE OF status ON inventory_batch_items
        WHEN NEW.status IS NOT OLD.status AND
            (NEW.status='not_found' OR (NEW.action='update' AND NEW.status IN ('success','error','unknown')))
        BEGIN
            INSERT INTO domain_events(area,entity_id,owner,subject,state,rule)
            VALUES('inventory',NEW.batch_id,NEW.owner,NEW.server_id,NEW.status,
                CASE WHEN NEW.status='not_found' THEN 'missing'
                     WHEN NEW.status IN ('error','unknown') THEN 'delivery' END);
        END;
    """,
    )
    install_functions(db)
