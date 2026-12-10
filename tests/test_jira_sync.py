from types import SimpleNamespace
from unittest.mock import Mock

from omegaApp.db import get_db
from omegaApp.modules import issues
from omegaApp.modules.jira_integration import JiraIntegration


def _ticket(key, **kwargs):
    return dict(
        {
            "key": key,
            "category": "done",
            "priority": "Highest",
            "url": f"https://jira.invalid/browse/{key}",
            "summary": "remote summary",
            "labels": [],
        },
        **kwargs,
    )


def test_sync_reconciles_creation_before_retry_and_preserves_local_fields(
    app, client, monkeypatch
):
    jira = Mock()
    monkeypatch.setattr(issues, "JiraIntegration", lambda: jira)
    app.config["JIRA_DEFAULT_PROJECT"] = "DEMO"
    issue_id = client.post(
        "/issues/create",
        json={
            "server_name": "node",
            "description": "local details",
            "location": "room",
        },
    ).json["id"]
    path = f"/issues/{issue_id}/create-jira"
    jira.create_issue.return_value = {"success": False}
    assert client.post(path, json={}).status_code == 502
    token = jira.create_issue.call_args.kwargs["label"]
    ticket = _ticket("DEMO-1", labels=[token])
    jira.search_team_issues.return_value = {"success": True, "issues": [ticket]}
    assert client.post("/issues/sync-jira").json["synced_issues"] == [
        {"id": issue_id, "jira_key": "DEMO-1"}
    ]
    assert client.post(path, json={}).json["jira_key"] == "DEMO-1"
    jira.create_issue.assert_called_once()
    jira.jira.search_issues.assert_not_called()
    (row,) = client.get("/issues/list?status=all").json
    assert row["description"] == "local details" and row["created_by"] == "alice"
    assert (
        row["status"] == "resolved" and row["resolved_at"] and row["priority"] == "high"
    )

    with app.app_context(), get_db() as db:
        db.execute("UPDATE issues SET updated_at='2020-01-01 00:00:00'")
    assert client.post("/issues/sync-jira").status_code == 200
    assert (
        client.get("/issues/list?status=all").json[0]["updated_at"]
        == "2020-01-01 00:00:00"
    )
    ticket.update(category="indeterminate", priority=None)
    assert client.post("/issues/sync-jira").status_code == 200
    (row,) = client.get("/issues/list?status=all").json
    assert (
        row["status"] == "in_progress"
        and row["resolved_at"] is None
        and row["priority"] == "high"
    )


def test_sync_rolls_back_ambiguous_remote_labels(app, client, monkeypatch):
    jira = Mock()
    monkeypatch.setattr(issues, "JiraIntegration", lambda: jira)
    app.config["JIRA_DEFAULT_PROJECT"] = "DEMO"
    issue_id = client.post(
        "/issues/create",
        json={"server_name": "node", "description": "note", "location": "room"},
    ).json["id"]
    with app.app_context(), get_db() as db:
        db.execute(
            "INSERT INTO jira_creations(issue_id,project,token) VALUES (?,'DEMO','omega-test')",
            (issue_id,),
        )
    jira.search_team_issues.return_value = {
        "success": True,
        "issues": [
            _ticket("DEMO-1", labels=["omega-test"]),
            _ticket("DEMO-2", labels=["omega-test"]),
        ],
    }
    assert client.post("/issues/sync-jira").status_code == 409
    (row,) = client.get("/issues/list?status=all").json
    assert row["status"] == "open" and row["jira_task_id"] is None


def test_user_metadata_uses_python_jira_sdk_contract():
    integration = object.__new__(JiraIntegration)
    jira = integration.jira = Mock()
    jira.myself.return_value = {"accountId": "user-1", "displayName": "Jira user"}
    jira.user.return_value = SimpleNamespace(
        raw={"groups": {"items": [{"name": "team", "groupId": "group"}]}}
    )
    jira.my_permissions.return_value = {
        "permissions": {"BROWSE_PROJECTS": {"havePermission": True}}
    }
    assert integration.get_current_user()["user"]["displayName"] == "Jira user"
    assert integration.get_user_groups()["groups"] == [
        {"name": "team", "groupId": "group"}
    ]
    jira.user.assert_called_once_with("user-1", expand="groups")
    assert integration.get_user_permissions()["permissions"]["BROWSE_PROJECTS"][
        "havePermission"
    ]
