"""Merge external Jira-owned fields and checkpoint only fully applied updates."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from filelock import FileLock, Timeout
from flask import current_app

from ..db import get_db
from .jira_rest import JiraFailure, quoted


def timestamp(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (ValueError, TypeError) as exc:
        raise JiraFailure(
            "jira_timestamp", "Jira returned an invalid timestamp"
        ) from exc
    if parsed.tzinfo is None:
        raise JiraFailure(
            "jira_timestamp", "Jira returned a timestamp without a timezone"
        )
    return parsed.astimezone(UTC).isoformat(timespec="milliseconds")


def merge_issue(db, project, entry):
    key = entry["key"]
    remote_id = str(entry["id"]) if entry.get("id") else None
    identities = db.execute(
        "SELECT * FROM issues WHERE jira_task_id=? OR jira_issue_id=?", (key, remote_id)
    ).fetchall()
    if len(identities) > 1:
        raise JiraFailure(
            "jira_link_conflict", "Conflicting Jira ticket identifiers", 409
        )
    linked = identities[0] if identities else None
    for label in entry.get("labels", []):
        if not isinstance(label, str) or not label.startswith("omega-"):
            continue
        claimed = db.execute(
            """SELECT i.* FROM issues i JOIN jira_creations c ON c.issue_id=i.id
            WHERE c.token=? AND c.project=?""",
            (label, project),
        ).fetchone()
        if claimed:
            if (linked and linked["id"] != claimed["id"]) or (
                claimed["jira_task_id"] not in (None, "", key)
                and (not remote_id or remote_id != claimed["jira_issue_id"])
            ):
                raise JiraFailure(
                    "jira_link_conflict",
                    "Conflicting Jira links require reconciliation",
                    409,
                )
            linked = claimed
    if linked and remote_id and linked["jira_issue_id"] not in (None, remote_id):
        raise JiraFailure(
            "jira_link_conflict", "Jira key belongs to another ticket", 409
        )
    updated = timestamp(entry.get("updated"))
    if (
        linked
        and linked["jira_remote_updated"]
        and updated
        and updated < linked["jira_remote_updated"]
    ):
        return linked["id"]
    status = {"done": "resolved", "indeterminate": "in_progress", "new": "open"}.get(
        entry["category"]
    )
    if not status:
        raise JiraFailure(
            "jira_status_category", "Unrecognized Jira workflow status category"
        )
    priority = {
        "lowest": "low",
        "low": "low",
        "medium": "medium",
        "high": "high",
        "highest": "high",
    }.get((entry.get("priority") or "").lower())
    if linked:
        issue_id = linked["id"]
        changes = {
            "jira_task_id": key,
            "jira_issue_id": remote_id or linked["jira_issue_id"],
            "jira_url": entry["url"],
            "status": status,
        }
        if priority and current_app.config.get("JIRA_PRIORITY_OWNER", "jira") == "jira":
            changes["priority"] = priority
        if (
            linked["created_by"] == "JIRA_SYNC"
            and linked["server_name"] == linked["jira_task_id"]
        ):
            changes["server_name"] = key
        if any(linked[k] != v for k, v in changes.items()) or bool(
            linked["resolved_at"]
        ) != (status == "resolved"):
            assignments = ", ".join(f"{field}=?" for field in changes)
            db.execute(
                f"""UPDATE issues SET {assignments},resolved_at=CASE WHEN ?='resolved'
                THEN COALESCE(resolved_at,CURRENT_TIMESTAMP) END,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                (*changes.values(), status, issue_id),
            )
    else:
        issue_id = db.execute(
            """INSERT INTO issues(server_name,location,description,priority,status,jira_issue_id,
            jira_task_id,jira_url,created_by,resolved_at) VALUES (?,'JIRA',?,?,?,?,?,?,'JIRA_SYNC',
            CASE WHEN ?='resolved' THEN CURRENT_TIMESTAMP END)""",
            (
                key,
                entry["summary"],
                priority or "medium",
                status,
                remote_id,
                key,
                entry["url"],
                status,
            ),
        ).lastrowid
    db.execute(
        "UPDATE issues SET jira_remote_updated=COALESCE(?,jira_remote_updated),jira_synced_at=CURRENT_TIMESTAMP WHERE id=?",
        (updated, issue_id),
    )
    db.execute(
        "UPDATE jira_creations SET state='linked',error_code=NULL,retry_at=NULL,updated_at=CURRENT_TIMESTAMP WHERE issue_id=? AND state!='linked'",
        (issue_id,),
    )
    return issue_id


def synchronize(jira, project):
    config = current_app.config
    mode = config.get("JIRA_DEPLOYMENT") or "legacy"
    scope = "|".join(
        str(x or "")
        for x in (
            config.get("JIRA_SERVER"),
            mode,
            project,
            config.get("JIRA_ISSUE_TYPE_ID"),
            config.get("JIRA_SERVICE_DESK_ID"),
            config.get("JIRA_REQUEST_TYPE_ID"),
        )
    )
    lock = FileLock(config["DATABASE"] + ".jira-sync.lock", timeout=0)
    try:
        with lock:
            return _synchronize(jira, project, mode, scope)
    except Timeout as exc:
        raise JiraFailure(
            "jira_busy", "Jira synchronization is already running", 409
        ) from exc


def _synchronize(jira, project, mode, scope):
    db = get_db()
    config = current_app.config
    prev = db.execute(
        "SELECT updated FROM jira_sync_checkpoints WHERE scope=?", (scope,)
    ).fetchone()
    checkpoint = prev["updated"] if prev else None
    if mode == "legacy":
        result = jira.search_team_issues(project, "AND type = Incident ORDER BY key")
        if not result["success"]:
            raise JiraFailure("jira_sync", "Jira synchronization failed")
        pages = [result["issues"]]
    else:
        if not jira.jira:
            raise JiraFailure("jira_unavailable", "Jira unavailable", 503)
        jql = f"project = {quoted(config.get('JIRA_PROJECT_ID') or project)}"
        if config.get("JIRA_ISSUE_TYPE_ID"):
            jql += " AND issuetype = " + quoted(config["JIRA_ISSUE_TYPE_ID"])
        elif not config.get("JIRA_SERVICE_DESK_ID"):
            raise JiraFailure(
                "jira_configuration",
                "Configure the Jira issue type before synchronizing",
                422,
            )
        if config.get("JIRA_SERVICE_DESK_ID"):
            # Request type names are tenant-specific; only synchronize requests linked to local issues.
            jsm = True
        else:
            jsm = False
        if checkpoint:
            since = datetime.fromisoformat(checkpoint) - timedelta(minutes=2)
            zone = ZoneInfo(config.get("JIRA_QUERY_TIMEZONE") or "UTC")
            jql += " AND updated >= " + quoted(
                since.astimezone(zone).strftime("%Y/%m/%d %H:%M")
            )
        pages = jira.rest.issue_pages(jql + " ORDER BY updated ASC, key ASC")
    synced = []
    for page in pages:
        with db:
            db.execute("BEGIN IMMEDIATE")
            for entry in page:
                value = timestamp(entry.get("updated"))
                if value and (not checkpoint or value > checkpoint):
                    checkpoint = value
                if mode != "legacy" and jsm:
                    linked = db.execute(
                        "SELECT 1 FROM issues WHERE jira_task_id=? OR jira_issue_id=?",
                        (entry["key"], entry["id"]),
                    ).fetchone()
                    if not linked and not any(
                        db.execute(
                            "SELECT 1 FROM jira_creations WHERE token=? AND project=?",
                            (label, project),
                        ).fetchone()
                        for label in entry["labels"]
                        if isinstance(label, str) and label.startswith("omega-")
                    ):
                        continue
                synced.append(
                    {"id": merge_issue(db, project, entry), "jira_key": entry["key"]}
                )
            if checkpoint:
                db.execute(
                    """INSERT INTO jira_sync_checkpoints(scope,updated) VALUES (?,?) ON CONFLICT(scope)
                    DO UPDATE SET updated=MAX(updated,excluded.updated)""",
                    (scope, checkpoint),
                )
    return synced
