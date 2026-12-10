"""Apply only transitions reported by Jira and confirm the resulting remote state."""

from urllib.parse import quote
from uuid import UUID

from filelock import FileLock, Timeout
from flask import current_app

from ..db import get_db
from .jira_rest import JiraFailure, wait_seconds
from .jira_sync import timestamp


def remote(call, *, mutation=False):
    """Normalize legacy SDK failures; the explicit REST adapter already classifies them."""
    try:
        return call()
    except JiraFailure:
        raise
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        if status == 429:
            headers = getattr(getattr(exc, "response", None), "headers", {})
            raise JiraFailure(
                "jira_rate_limited",
                "Jira rate limit reached",
                429,
                wait_seconds(headers.get("Retry-After")),
            ) from exc
        rejected = status in (400, 401, 403, 404, 409, 422)
        raise JiraFailure(
            "jira_rejected" if rejected else "jira_unavailable",
            "Jira could not complete the workflow operation",
            status if rejected and status != 401 else 502,
            uncertain=mutation and not rejected,
        ) from exc


def observe(jira, row):
    ref = row["jira_issue_id"] or row["jira_task_id"]
    if not ref:
        raise JiraFailure("jira_link_required", "Issue has no linked Jira ticket", 409)
    if not jira.jira:
        raise JiraFailure("jira_unavailable", "Jira unavailable", 503)
    rest = getattr(jira, "rest", None)
    if rest:
        path = rest.platform + "/issue/" + quote(str(ref), safe="")
        data = rest.request("GET", path, params={"fields": "status,updated"})
    else:
        data = remote(lambda: jira.jira.issue(ref, fields="status,updated").raw)
    try:
        status = data["fields"]["status"]
        updated = timestamp(data["fields"]["updated"])
        if not updated or not data["id"] or not status["id"]:
            raise ValueError()
        if row["jira_issue_id"] and row["jira_issue_id"] != str(data["id"]):
            raise JiraFailure("jira_link_conflict", "Jira ticket identity changed", 409)
        return {
            "id": str(data["id"]),
            "updated": updated,
            "status": str(status["id"]),
            "category": status["statusCategory"]["key"],
        }
    except (TypeError, KeyError, ValueError) as exc:
        raise JiraFailure("jira_response", "Incomplete Jira workflow state") from exc


def choices(jira, ref):
    rest = getattr(jira, "rest", None)
    rows = remote(lambda: rest.transitions(ref) if rest else jira.jira.transitions(ref))
    try:
        return [
            {"id": str(t["id"]), "name": t["name"], "target": str(t["to"]["id"])}
            for t in rows
        ]
    except (TypeError, KeyError) as exc:
        raise JiraFailure("jira_response", "Invalid Jira transitions") from exc


def confirm(db, issue_id, job, snapshot):
    if (
        not job
        or job["state"] not in ("dispatching", "unknown", "accepted")
        or job["target_status"].removeprefix("same:") != snapshot["status"]
        or (job["target_status"].startswith("same:") and job["state"] != "accepted")
        or snapshot["updated"] <= job["expected_updated"]
    ):
        return
    local = {"new": "open", "indeterminate": "in_progress", "done": "resolved"}.get(
        snapshot["category"]
    )
    if not local:
        raise JiraFailure(
            "jira_status_category", "Unrecognized Jira workflow status category"
        )
    with db:
        db.execute(
            "UPDATE jira_transitions SET state='confirmed' WHERE issue_id=? AND request_id=?",
            (issue_id, job["request_id"]),
        )
        db.execute(
            """UPDATE issues SET status=?,jira_remote_updated=?,jira_synced_at=CURRENT_TIMESTAMP,
            updated_at=CURRENT_TIMESTAMP,resolved_at=CASE WHEN ?='resolved' THEN COALESCE(resolved_at,CURRENT_TIMESTAMP) END
            WHERE id=? AND (jira_remote_updated IS NULL OR jira_remote_updated<=?)""",
            (local, snapshot["updated"], local, issue_id, snapshot["updated"]),
        )


def workflow(jira, issue_id, intent=None):
    try:
        with FileLock(
            f"{current_app.config['DATABASE']}.jira-{issue_id}.lock", timeout=0
        ):
            return _workflow(jira, issue_id, intent)
    except Timeout as exc:
        raise JiraFailure("jira_busy", "Jira operation in progress", 409) from exc


def _workflow(jira, issue_id, intent):
    db = get_db()
    row = db.execute("SELECT * FROM issues WHERE id=?", (issue_id,)).fetchone()
    if not row:
        raise JiraFailure("issue_not_found", "Issue not found", 404)
    snapshot = observe(jira, row)

    def job():
        return db.execute(
            "SELECT * FROM jira_transitions WHERE issue_id=?", (issue_id,)
        ).fetchone()

    confirm(db, issue_id, job(), snapshot)
    current = job()
    if intent is None:
        return {
            "updated": snapshot["updated"],
            "transitions": choices(jira, snapshot["id"]),
            "state": current["state"] if current else None,
        }, 200
    try:
        token = str(UUID(intent["request_id"]))
        transition = intent["transition_id"]
        version = intent["expected_updated"]
        if not isinstance(transition, str) or not isinstance(version, str):
            raise TypeError()
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise JiraFailure(
            "invalid_transition", "Invalid transition request", 400
        ) from exc
    if current and current["request_id"] == token:
        if (current["transition_id"], current["expected_updated"]) != (
            transition,
            version,
        ):
            raise JiraFailure(
                "jira_conflict",
                "Request identifier was reused with different values",
                409,
            )
        if current["state"] == "confirmed":
            return {"state": "confirmed"}, 200
    if current and current["state"] in ("dispatching", "unknown", "accepted"):
        raise JiraFailure(
            "jira_ambiguous",
            "Previous transition requires confirmation in Jira",
            409,
            uncertain=True,
        )
    if version != snapshot["updated"]:
        raise JiraFailure(
            "jira_stale", "Jira issue changed since transitions were loaded", 409
        )
    available = {item["id"]: item for item in choices(jira, snapshot["id"])}
    if transition not in available:
        raise JiraFailure(
            "jira_transition_unavailable", "Transition is unavailable", 409
        )
    target = available[transition]["target"]
    if target == snapshot["status"]:
        target = "same:" + target
    with db:
        other = db.execute(
            "SELECT issue_id FROM jira_transitions WHERE request_id=?", (token,)
        ).fetchone()
        if other and other["issue_id"] != issue_id:
            raise JiraFailure(
                "jira_conflict", "Transition request identifier already used", 409
            )
        db.execute(
            """INSERT INTO jira_transitions VALUES(?,?,?,?,?,'dispatching')
            ON CONFLICT(issue_id) DO UPDATE SET request_id=excluded.request_id,transition_id=excluded.transition_id,
            expected_updated=excluded.expected_updated,target_status=excluded.target_status,state='dispatching'""",
            (issue_id, token, transition, version, target),
        )
    try:
        rest = getattr(jira, "rest", None)
        if rest:
            rest.request(
                "POST",
                rest.platform
                + "/issue/"
                + quote(snapshot["id"], safe="")
                + "/transitions",
                mutation=True,
                json={"transition": {"id": transition}},
            )
        else:
            remote(
                lambda: jira.jira.transition_issue(snapshot["id"], transition),
                mutation=True,
            )
    except JiraFailure as exc:
        with db:
            db.execute(
                "UPDATE jira_transitions SET state=? WHERE issue_id=?",
                ("unknown" if exc.uncertain else "rejected", issue_id),
            )
        raise
    with db:
        db.execute(
            "UPDATE jira_transitions SET state='accepted' WHERE issue_id=?", (issue_id,)
        )
    try:
        confirm(db, issue_id, job(), observe(jira, row))
    except JiraFailure as exc:
        raise JiraFailure(
            "jira_confirmation",
            "Jira transition is awaiting confirmation",
            uncertain=True,
        ) from exc
    if job()["state"] == "confirmed":
        return {"state": "confirmed"}, 200
    return {"state": "unknown"}, 202
