"""Persist operator intent before contacting Jira; reconcile ambiguous creations by token."""

import json
import time
from uuid import uuid4

from filelock import FileLock, Timeout
from flask import current_app

from ..db import get_db
from .jira_rest import JiraFailure


def enqueue(db, issue_id, project, hardware_type=None):
    db.execute(
        """INSERT OR IGNORE INTO jira_creations(issue_id,project,token,state,payload,updated_at)
                  VALUES(?,?,?,'pending',?,CURRENT_TIMESTAMP)""",
        (
            issue_id,
            project,
            "omega-" + uuid4().hex,
            json.dumps({"hardware_type": hardware_type}),
        ),
    )


def set_state(issue_id, state, error=None, retry_at=None):
    with get_db() as db:
        db.execute(
            """UPDATE jira_creations SET state=?,error_code=?,retry_at=?,updated_at=CURRENT_TIMESTAMP
                      WHERE issue_id=? AND state!='linked'""",
            (state, error, retry_at, issue_id),
        )


def run_job(issue_id, jira):
    try:
        with FileLock(
            f"{current_app.config['DATABASE']}.jira-{issue_id}.lock", timeout=0
        ):
            return _run_locked(issue_id, jira)
    except Timeout as exc:
        raise JiraFailure(
            "jira_busy", "Jira creation is already being processed", 409
        ) from exc


def _run_locked(issue_id, jira):
    db = get_db()
    issue = db.execute("SELECT * FROM issues WHERE id=?", (issue_id,)).fetchone()
    job = db.execute(
        "SELECT * FROM jira_creations WHERE issue_id=?", (issue_id,)
    ).fetchone()
    if issue["jira_task_id"]:
        return {
            "success": True,
            "state": "linked",
            "jira_key": issue["jira_task_id"],
            "jira_url": issue["jira_url"],
        }
    if not jira.jira:
        raise JiraFailure("jira_unavailable", "Jira unavailable", 503)
    if job["retry_at"] and job["retry_at"] > time.time():
        raise JiraFailure(
            "jira_rate_limited",
            "Jira rate limit reached",
            429,
            job["retry_at"] - int(time.time()),
        )
    if job["state"] in ("unknown", "dispatching"):
        try:
            if current_app.config.get("JIRA_DEPLOYMENT") in ("cloud", "data_center"):
                matches = jira.rest.reconcile(job["project"], job["token"])
            else:
                remote = jira.jira.search_issues(
                    f'labels = "{job["token"]}"', maxResults=2
                )
                matches = [
                    {"key": r.key, "url": r.permalink(), "id": getattr(r, "id", None)}
                    for r in remote
                ]
        except JiraFailure as exc:
            set_state(
                issue_id,
                "unknown",
                exc.code,
                int(time.time()) + exc.retry_after if exc.retry_after else None,
            )
            raise
        except Exception as exc:
            raise JiraFailure(
                "jira_lookup_failed",
                "Jira reconciliation unavailable",
                502,
                uncertain=True,
            ) from exc
        if len(matches) != 1:
            set_state(issue_id, "unknown", "jira_ambiguous")
            raise JiraFailure(
                "jira_ambiguous",
                "Previous creation requires reconciliation in Jira",
                409,
                uncertain=True,
            )
        key, url, remote_id = matches[0]["key"], matches[0]["url"], matches[0].get("id")
    else:
        set_state(issue_id, "dispatching")
        try:
            result = jira.create_issue(
                f"Server Issue: {issue['server_name']} - {issue['location']}",
                issue["description"],
                job["project"],
                hardware_type=json.loads(job["payload"]).get("hardware_type"),
                label=job["token"],
            )
            if not result.get("success"):
                raise JiraFailure(
                    "jira_unknown",
                    "Jira creation outcome unknown; retry to reconcile",
                    uncertain=True,
                )
            key, url, remote_id = (
                result["issue_key"],
                result["url"],
                result.get("issue_id"),
            )
        except JiraFailure as exc:
            set_state(
                issue_id,
                "unknown" if exc.uncertain else "rejected",
                exc.code,
                int(time.time()) + exc.retry_after if exc.retry_after else None,
            )
            raise
        except Exception as exc:
            set_state(issue_id, "unknown", "jira_unknown")
            raise JiraFailure(
                "jira_unknown", "Jira creation outcome unknown", uncertain=True
            ) from exc
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute(
            "SELECT jira_task_id,jira_issue_id FROM issues WHERE id=?", (issue_id,)
        ).fetchone()
        if (
            current["jira_task_id"]
            and current["jira_task_id"] != key
            and (not remote_id or current["jira_issue_id"] != remote_id)
        ):
            raise JiraFailure(
                "jira_link_conflict",
                "Jira issue is already linked to a different ticket",
                409,
            )
        different = db.execute(
            "SELECT id FROM issues WHERE id!=? AND (jira_task_id=? OR jira_issue_id=?)",
            (issue_id, key, remote_id),
        ).fetchone()
        if different:
            raise JiraFailure(
                "jira_link_conflict",
                "Another local issue already claimed the Jira ticket",
                409,
            )
        db.execute(
            "UPDATE issues SET jira_task_id=?, jira_url=?, jira_issue_id=COALESCE(?,jira_issue_id) WHERE id=?",
            (key, url, remote_id, issue_id),
        )
        db.execute(
            "UPDATE jira_creations SET state='linked',error_code=NULL,retry_at=NULL,updated_at=CURRENT_TIMESTAMP WHERE issue_id=?",
            (issue_id,),
        )
    return {"success": True, "state": "linked", "jira_key": key, "jira_url": url}
