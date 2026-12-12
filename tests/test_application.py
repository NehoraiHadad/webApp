from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from omegaApp.chat_manager import ChatManager
from omegaApp.modules.dcim_analyzer import DCIMAnalyzer
from omegaApp.modules.dcim_client import DCIMClient


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/logs",
        "/issues/",
        "/dashboard",
        "/panels/",
        "/automations/",
        "/duty-roster/",
    ],
)
def test_pages_require_identity_and_render(path, app, client):
    assert app.test_client().get(path).status_code == 401
    assert client.get(path).status_code == 200


def test_roles_and_service_credentials(app, client):
    basic = app.test_client()
    assert basic.get("/", auth=("alice", "fixture")).status_code == 200
    assert basic.get("/", headers={"X-Remote-User": "alice"}).status_code == 401
    client.environ_base["REMOTE_USER"] = "reader"
    assert client.get("/api/logs/initial").status_code == 403
    assert client.post("/api/automations/start-automation", json={}).status_code == 403
    client.environ_base["REMOTE_USER"] = "alice"
    assert (
        client.post(
            "/duty-roster/api/members",
            json={},
            headers={"Origin": "https://other.invalid"},
        ).status_code
        == 403
    )


def test_chat_isolation_and_state_cleanup(app, client, monkeypatch):
    async def answer(manager, message, history):
        manager.conversation_state.add_pending_question(
            {"text": "Which server?", "context_key": "target"}
        )
        return {"response": "Select a server"}

    monkeypatch.setattr(ChatManager, "handle_message", answer)
    key = {"X-Conversation-Id": "one"}
    assert (
        client.post("/chat/message", headers=key, json={"message": "start"}).status_code
        == 200
    )
    assert client.get("/chat/state", headers=key).json["pending_questions_count"] == 1
    assert (
        client.get("/chat/state", headers={"X-Conversation-Id": "two"}).json[
            "pending_questions_count"
        ]
        == 0
    )
    client.environ_base["REMOTE_USER"] = "bob"
    assert client.get("/chat/state", headers=key).json["pending_questions_count"] == 0
    client.environ_base["REMOTE_USER"] = "alice"
    assert client.post("/chat/state/clear", headers=key).status_code == 200
    assert client.get("/chat/state", headers=key).json["pending_questions_count"] == 0


def test_model_gateway_and_local_issue_creation(app, client, monkeypatch):
    fn = AsyncMock(return_value="corrected")
    monkeypatch.setattr(app.llm_client, "generate_response", fn)
    assert (
        client.post("/api/automations/check-text", json={"text": "example"}).json[
            "result"
        ]
        == "corrected"
    )
    row = client.post(
        "/issues/create",
        json={
            "server_name": "demo",
            "location": "rack",
            "description": "note",
            "created_by": "other",
        },
    )
    assert row.status_code == 201
    assert client.get("/issues/" + str(row.json["id"])).json["created_by"] == "alice"
    assert client.put("/issues/999/update", json={"priority": "low"}).status_code == 404


def test_inventory_snapshot_handles_replace_and_delete(app, client):
    folder = Path(app.config["SERVERS_DATA_DIR"])
    folder.mkdir()
    file = folder / "input.json"
    file.write_text('{"fallback":{"Network":{"mgmt_ip":"192.0.2.1"}}}')
    assert client.get("/api/servers/192.0.2.1").status_code == 200
    file.write_text('{"second":{"hostname":"two"}}')
    assert client.get("/api/servers/192.0.2.1").status_code == 404
    assert client.get("/api/servers/second").status_code == 200
    file.unlink()
    assert client.get("/api/servers").json["data"] == []


def test_dcim_exact_identity_and_stable_fields(monkeypatch):
    client = DCIMClient()
    analyzer = DCIMAnalyzer(client)
    monkeypatch.setattr(
        client, "iter_assets", lambda *args: iter([{"id": "a", "serialNumber": "123"}])
    )
    record = {"id": "a", "serial_number": "123", "name": "old"}
    monkeypatch.setattr(client, "get_asset_details", lambda id: record.copy())
    sent = []
    monkeypatch.setattr(
        client, "update_asset", lambda id, payload: sent.append((id, payload))
    )
    data = {"serial": "123", "hostname": "new"}
    assert analyzer.analyze_server(data)["differences"][0]["field"] == "hostname"
    assert analyzer.update_dcim(data, ["hostname"])["status"] == "error"
    assert sent == [("a", {"name": "new"})]
    monkeypatch.setattr(client, "update_asset", lambda id, payload: record.update(payload))
    assert analyzer.update_dcim(data, ["hostname"])["status"] == "success"
    assert analyzer.update_dcim(data, ["hostname"])["status"] == "no_updates"
    assert (
        analyzer.analyze_server({"location": {"data_center": "X"}})["status"]
        == "not_found"
    )


def test_logs_apply_same_filter_to_current_and_archive(tmp_path, client, monkeypatch):
    from omegaApp.logger_manager import LoggerManager

    p = tmp_path / "agent.log"
    p.write_text("2026-01-02 - x - INFO - alpha\n2026-01-02 - x - INFO - beta\n")
    p.with_suffix(".log.2026-01-01").write_text("2026-01-01 - x - INFO - alpha\n")
    monkeypatch.setattr(LoggerManager(), "log_file", str(p))
    response = client.get(
        "/api/logs/search?start_date=2026-01-01&end_date=2026-01-02&keyword=alpha"
    )
    assert sum(map(len, response.json["results"].values())) == 2
    assert client.get("/api/logs/initial?lineCount=0").status_code == 400


def test_jira_timeout_reconciles_without_second_submission(app, client, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from omegaApp.modules import issues

    jira = Mock()
    jira.create_issue.return_value = {"success": False}
    jira.jira.search_issues.return_value = [
        SimpleNamespace(key="TEST-1", permalink=lambda: "https://jira.invalid/TEST-1")
    ]
    monkeypatch.setattr(issues, "JiraIntegration", lambda: jira)
    app.config["JIRA_DEFAULT_PROJECT"] = "TEST"
    issue = client.post(
        "/issues/create",
        json={"server_name": "test", "location": "lab", "description": "fixture"},
    ).json["id"]
    path = f"/issues/{issue}/create-jira"
    assert client.post(path, json={}).status_code == 502
    assert client.post(path, json={}).json["jira_key"] == "TEST-1"
    assert client.post(path, json={}).json["jira_key"] == "TEST-1"
    jira.create_issue.assert_called_once()
    label = jira.create_issue.call_args.kwargs["label"]
    jira.jira.search_issues.assert_called_once_with(f'labels = "{label}"', maxResults=2)


def test_dcim_detail_option(client, monkeypatch):
    from importlib import import_module
    from unittest.mock import Mock

    module = import_module("omegaApp.routes.dcim_api")
    monkeypatch.setattr(module, "_ensure_dcim_auth", lambda: None)
    search = Mock(return_value={"id": "sample"})
    monkeypatch.setattr(module.dcim_manager.client, "search_asset", search)
    path = "/api/dcim/assets/search"
    assert (
        client.post(
            path, json={"query": "sample", "include_details": "false"}
        ).status_code
        == 200
    )
    assert search.call_args.args[1] is False
    assert (
        client.post(
            path, json={"query": "sample", "include_details": "unexpected"}
        ).status_code
        == 400
    )


def test_current_chat_turn_and_history(app, client, monkeypatch):
    model = AsyncMock(side_effect=['{"name":"chat"}', "reply"])
    monkeypatch.setattr(app.llm_client, "generate_response", model)
    client.environ_base["REMOTE_USER"] = "reader"
    response = client.post(
        "/chat/message",
        json={
            "message": "current",
            "chat_history": [{"role": "bot", "content": "previous"}],
        },
    )
    assert response.json["response"] == "reply"
    assert model.await_args_list[0].args[0][-1] == {
        "role": "user",
        "content": "current",
    }
