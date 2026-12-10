from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from omegaApp.db import get_db
from omegaApp.modules import issues
from omegaApp.modules.jira_rest import JiraFailure, JiraRest


def adapter(mode="cloud", **extra):
    client = JiraRest(
        dict(
            JIRA_DEPLOYMENT=mode,
            JIRA_SERVER="https://jira.invalid",
            JIRA_EMAIL="me@example.test",
            JIRA_API_TOKEN="stub",
            JIRA_PROJECT_ID="11",
            JIRA_ISSUE_TYPE_ID="22",
            **extra,
        )
    )
    client.session.request = Mock()
    return client


def reply(body, status=200, headers=None):
    response = Mock(status_code=status, headers=headers or {})
    response.json.return_value = body
    return response


def fields(keys):
    return [{"fieldId": key, "required": True} for key in keys]


@pytest.mark.parametrize("mode", ["cloud", "data_center", "jsm"])
def test_create_http_contract(mode):
    jsm = mode == "jsm"
    jira = adapter(
        "cloud" if jsm else mode,
        **({"JIRA_SERVICE_DESK_ID": "3", "JIRA_REQUEST_TYPE_ID": "4"} if jsm else {}),
    )
    items = fields(["summary", "description", "labels"])
    if jsm:
        meta = {"requestTypeFields": items}
        endpoint = "/rest/servicedeskapi/request"
        issue = {"issueId": "55", "issueKey": "OPS-1"}
    elif mode == "cloud":
        meta = {"fields": items, "total": len(items)}
        endpoint = "/rest/api/3/issue"
        issue = {"id": "55", "key": "OPS-1"}
    else:
        meta = {
            "projects": [
                {
                    "id": "11",
                    "issuetypes": [
                        {"id": "22", "fields": {v["fieldId"]: v for v in items}}
                    ],
                }
            ]
        }
        endpoint = "/rest/api/2/issue"
        issue = {"id": "55", "key": "OPS-1"}
    jira.session.request.side_effect = [reply(meta), reply(issue, 201)]
    assert (
        jira.create("Summary", "First line\nSecond line", "omega-id")["issue_id"]
        == "55"
    )
    read, write = jira.session.request.call_args_list
    assert read.args[0] == "GET"
    assert write.args == ("POST", "https://jira.invalid" + endpoint)
    payload = write.kwargs["json"]
    values = payload["requestFieldValues" if jsm else "fields"]
    assert values["labels"] == ["omega-id"]
    if jsm:
        assert (payload["serviceDeskId"], payload["requestTypeId"]) == ("3", "4")
    else:
        assert values["project"] == {"id": "11"} and values["issuetype"] == {"id": "22"}
    if mode == "cloud":
        assert [p["content"][0]["text"] for p in values["description"]["content"]] == [
            "First line",
            "Second line",
        ]
    else:
        assert isinstance(values["description"], str)
    if mode == "data_center":
        assert jira.session.headers["Authorization"] == "Bearer stub"


def test_metadata_rejects_missing_correlation_field_before_create():
    jira = adapter()
    jira.session.request.return_value = reply(
        {"fields": fields(["summary", "description"]), "total": 2}
    )
    with pytest.raises(JiraFailure, match="fields") as failure:
        jira.create("summary", "description", "omega-test")
    assert not failure.value.uncertain and jira.session.request.call_count == 1


def raw(key="OPS-1", rid="101", updated="2025-04-01T23:10:00Z"):
    return {
        "id": rid,
        "key": key,
        "fields": {
            "updated": updated,
            "summary": "Jira summary",
            "status": {"id": "1", "name": "First", "statusCategory": {"key": "new"}},
        },
    }


@pytest.mark.parametrize("mode", ["cloud", "data_center"])
def test_search_pagination(mode):
    jira = adapter(mode)
    if mode == "cloud":
        pages = [
            {"issues": [raw()], "nextPageToken": "next"},
            {"issues": [raw("OPS-2", "102")], "isLast": True},
        ]
    else:
        pages = [
            {"issues": [raw()], "total": 2, "startAt": 0},
            {"issues": [raw("OPS-2", "102")], "total": 2, "startAt": 1},
        ]
    jira.session.request.side_effect = [reply(p) for p in pages]
    assert [r["id"] for page in jira.issue_pages("query") for r in page] == [
        "101",
        "102",
    ]
    second = jira.session.request.call_args
    expected = "https://jira.invalid/rest/api/" + (
        "3/search/jql" if mode == "cloud" else "2/search"
    )
    assert second.args == ("GET", expected)
    assert second.kwargs["params"].get(
        "nextPageToken" if mode == "cloud" else "startAt"
    ) == ("next" if mode == "cloud" else 1)


def test_incremental_sync_recovers_page_failure_and_preserves_local_fields(
    app, client, monkeypatch
):
    jira = adapter()
    monkeypatch.setattr(
        issues, "JiraIntegration", lambda: SimpleNamespace(rest=jira, jira=jira)
    )
    app.config.update(
        JIRA_DEPLOYMENT="cloud", JIRA_PROJECT_ID="11", JIRA_ISSUE_TYPE_ID="22"
    )
    jira.session.request.side_effect = [
        reply({"issues": [raw()], "nextPageToken": "more"}),
        reply({}, 503),
    ]
    assert client.post("/issues/sync-jira").status_code == 502
    (item,) = client.get("/issues/list?status=all").json
    assert (
        client.put(
            f"/issues/{item['id']}/update", json={"resolution_notes": "local"}
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/issues/{item['id']}/update", json={"status": "resolved"}
        ).status_code
        == 409
    )
    assert (
        client.put(
            f"/issues/{item['id']}/update", json={"priority": "high"}
        ).status_code
        == 409
    )
    jira.session.request.side_effect = [
        reply(
            {"issues": [raw("OPS-42", updated="2025-04-02T00:00:00Z")], "isLast": True}
        )
    ]
    assert client.post("/issues/sync-jira").status_code == 200
    (renamed,) = client.get("/issues/list?status=all").json
    assert (
        renamed["id"] == item["id"]
        and renamed["jira_task_id"] == "OPS-42"
        and renamed["resolution_notes"] == "local"
    )
    assert (
        'updated >= "2025/04/01 23:08"'
        in jira.session.request.call_args.kwargs["params"]["jql"]
    )


def report(client, **extra):
    return client.post(
        "/issues/create",
        json={
            "description": "internal",
            "server_name": "node",
            "location": "room",
            **extra,
        },
    )


def test_durable_queue_validation_retry_and_rate_limit(app, client, monkeypatch):
    jira = Mock()
    monkeypatch.setattr(issues, "JiraIntegration", lambda: jira)
    app.config["JIRA_DEFAULT_PROJECT"] = "OPS"
    issue = report(client, queue_jira=True)
    assert issue.status_code == 201 and issue.json["jira_state"] == "pending"
    path = f"/issues/{issue.json['id']}/create-jira"
    jira.create_issue.side_effect = [
        JiraFailure("jira_validation", "Missing field", 422),
        JiraFailure("jira_rate_limited", "Wait", 429, 60),
        {
            "success": True,
            "issue_key": "OPS-1",
            "issue_id": "105",
            "url": "https://jira.invalid/browse/OPS-1",
        },
    ]
    worker = app.test_cli_runner().invoke(args=["issues", "jira-worker"])
    assert worker.exit_code == 1
    assert client.get(f"/issues/{issue.json['id']}").json["jira_state"] == "rejected"
    assert client.post(path, json={}).status_code == 429
    delayed = client.post(path, json={})
    assert delayed.status_code == 429 and int(delayed.headers["Retry-After"]) > 0
    assert jira.create_issue.call_count == 2
    with app.app_context(), get_db() as db:
        db.execute("UPDATE jira_creations SET retry_at=0")
    assert client.post(path, json={}).json["jira_key"] == "OPS-1"
    assert len({call.kwargs["label"] for call in jira.create_issue.call_args_list}) == 1
    jira.jira.search_issues.assert_not_called()


def test_uncertain_transition_reconciles_by_observation_without_replay(
    app, client, monkeypatch
):
    jira = adapter()
    monkeypatch.setattr(
        issues, "JiraIntegration", lambda: SimpleNamespace(rest=jira, jira=jira)
    )
    issue_id = report(client).json["id"]
    with app.app_context(), get_db() as db:
        db.execute(
            "UPDATE issues SET jira_issue_id='101',jira_task_id='OPS-1' WHERE id=?",
            (issue_id,),
        )
    path = f"/issues/{issue_id}/jira-transitions"
    before = raw()
    after = raw(updated="2025-04-02T00:00:00Z")
    after["fields"]["status"] = {"id": "3", "statusCategory": {"key": "done"}}
    choices = {"transitions": [{"id": "7", "name": "Close", "to": {"id": "3"}}]}
    jira.session.request.side_effect = [reply(before), reply(choices)]
    view = client.get(path).json
    payload = {
        "request_id": str(uuid4()),
        "transition_id": "7",
        "expected_updated": view["updated"],
    }
    jira.session.request.side_effect = [reply(before)]
    assert (
        client.post(path, json={**payload, "expected_updated": "old"}).status_code
        == 409
    )
    jira.session.request.side_effect = [reply(before), reply(choices), reply({}, 503)]
    assert client.post(path, json=payload).json["state"] == "unknown"
    jira.session.request.side_effect = [reply(before)]
    assert client.post(path, json=payload).status_code == 409
    jira.session.request.side_effect = [reply(after)]
    assert client.post(path, json=payload).json["state"] == "confirmed"
    assert (
        len([c for c in jira.session.request.call_args_list if c.args[0] == "POST"])
        == 1
    )
    assert client.get(f"/issues/{issue_id}").json["status"] == "resolved"


def test_retry_after_shared_across_workers(app):
    first = adapter()
    second = adapter()
    first.session.request.return_value = reply({}, 429, {"Retry-After": "45"})
    with app.app_context():
        with pytest.raises(JiraFailure) as rejected:
            first.request("GET", "/rest/api/3/myself")
        assert rejected.value.retry_after == 45
    with app.app_context(), pytest.raises(JiraFailure) as limited:
        second.request("GET", "/rest/api/3/myself")
    assert limited.value.status == 429
    second.session.request.assert_not_called()


def test_cli_checks_metadata_without_post(app, monkeypatch):
    rest = adapter()
    rest.session.request.return_value = reply(
        {"fields": fields(["summary", "description", "labels"]), "total": 3}
    )
    monkeypatch.setattr(issues, "JiraIntegration", lambda: SimpleNamespace(rest=rest))
    result = app.test_cli_runner().invoke(args=["issues", "jira-check"])
    assert result.exit_code == 0 and "/rest/api/3/issue" in result.output
    assert all(call.args[0] == "GET" for call in rest.session.request.call_args_list)
