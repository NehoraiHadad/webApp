import json
from unittest.mock import AsyncMock

from omegaApp.chat_manager import ChatManager


def test_action_asks_remaining_questions_before_dispatch(app, client, monkeypatch):
    model = AsyncMock(
        side_effect=[
            json.dumps({"name": "upgrade_server"}),
            json.dumps(
                {
                    "requires_more_info": True,
                    "missing_params": [
                        {"param_name": "server_name", "question": "Which server?"},
                        {
                            "param_name": "firmware_version",
                            "question": "Which firmware?",
                        },
                    ],
                }
            ),
            json.dumps(
                {
                    "endpoint": "/api/automations/prepare-automation",
                    "parameters": {},
                    "response": "Preparing a draft",
                }
            ),
            RuntimeError("summary unavailable"),
        ]
    )
    action = AsyncMock(return_value={"status": "success", "response": "Draft saved"})
    monkeypatch.setattr(app.llm_client, "generate_response", model)
    monkeypatch.setattr(ChatManager, "call_api", action)

    def send(message):
        return client.post("/chat/message", json={"message": message}).json

    assert send("Upgrade a server")["question"]["text"] == "Which server?"
    assert send("demo")["question"]["text"] == "Which firmware?"
    assert model.await_count == 2
    action.assert_not_awaited()
    reply = send("4.3")
    assert reply["response"] == "Draft saved"
    assert reply["state_summary"]["pending_questions_count"] == 0
    assert set(reply["state_summary"]["context_keys"]) == {
        "server_name",
        "firmware_version",
    }
    action.assert_awaited_once()


def test_action_failure_shows_api_outcome(app, client, monkeypatch):
    model = AsyncMock(
        side_effect=[
            json.dumps({"name": "find_server"}),
            json.dumps(
                {
                    "endpoint": "/api/dcim/assets/search",
                    "parameters": {},
                    "response": "Looking up server",
                }
            ),
        ]
    )
    monkeypatch.setattr(app.llm_client, "generate_response", model)
    monkeypatch.setattr(
        ChatManager,
        "call_api",
        AsyncMock(return_value={"status": "not_found", "response": "No such server"}),
    )
    reply = client.post("/chat/message", json={"message": "find server"}).json
    assert reply["type"] == "error"
    assert reply["message"] == "No such server"
    assert model.await_count == 2


DRAFT = "/api/automations/prepare-automation"
PARAMS = {
    "automation_type": "server_upgrade",
    "params": {"server_name": "fixture", "serial_number": "S1", "data": "4.3"},
}


def planner(monkeypatch, app, intent, endpoint, parameters):
    model = AsyncMock(
        side_effect=[
            json.dumps({"name": intent}),
            json.dumps({"endpoint": endpoint, "parameters": parameters}),
        ]
    )
    monkeypatch.setattr(app.llm_client, "generate_response", model)
    return model


def test_retry_recovers_exact_owned_draft_and_clear_blocks_replay(
    app, client, monkeypatch
):
    from uuid import uuid4

    from omegaApp.db import get_db

    model = planner(monkeypatch, app, "upgrade_server", DRAFT, PARAMS)
    headers = {"X-Conversation-Id": "draft", "Idempotency-Key": str(uuid4())}

    def post(message="prepare"):
        return client.post("/chat/message", headers=headers, json={"message": message})

    original = post()
    assert original.status_code == 200
    job_id = original.json["result"]["data"]["instance_id"]
    assert post().json == original.json
    assert post("another server").status_code == 409

    with app.app_context(), get_db() as db:
        assert (
            db.execute(
                "SELECT status FROM automations WHERE instance_id=?", (job_id,)
            ).fetchone()[0]
            == "draft"
        )
        # Simulate process death between committing the draft and saving the reply.
        db.execute("UPDATE chat_requests SET response=NULL")
    recovered = post().json
    assert recovered["delivery"] == "recovered"
    assert recovered["result"]["data"]["instance_id"] == job_id
    assert post().json == recovered
    assert model.await_count == 2
    app.config["ACCOUNTS"]["alice"]["role"] = "reader"
    assert post().status_code == 403
    app.config["ACCOUNTS"]["alice"]["role"] = "admin"
    assert client.post("/chat/state/clear", headers=headers).status_code == 200
    assert post().status_code == 410
    with app.app_context():
        assert get_db().execute("SELECT count(*) FROM automations").fetchone()[0] == 1


def test_readers_cannot_draft_even_if_model_proposes_it(app, client, monkeypatch):
    from omegaApp.db import get_db

    client.environ_base["REMOTE_USER"] = "reader"
    model = planner(monkeypatch, app, "upgrade_server", DRAFT, PARAMS)
    result = client.post("/chat/message", json={"message": "prepare"}).json
    assert result["type"] == "error"
    assert DRAFT not in model.await_args.args[0][0]["content"]
    with app.app_context():
        assert get_db().execute("SELECT count(*) FROM automations").fetchone()[0] == 0


def test_nested_schema_rejects_extra_or_mistyped_fields(app, client, monkeypatch):
    from omegaApp.db import get_db

    for invalid in (
        {**PARAMS["params"], "force_direct_upgrade": True},
        {**PARAMS["params"], "serial_number": True},
        {"server_name": "test", "data": "4.3"},
    ):
        planner(
            monkeypatch, app, "upgrade_server", DRAFT, {**PARAMS, "params": invalid}
        )
        result = client.post("/chat/message", json={"message": "prepare"}).json
        assert result["result"]["status"] == "invalid"
    with app.app_context():
        assert get_db().execute("SELECT count(*) FROM automations").fetchone()[0] == 0


def test_search_projects_upstream_result_and_limits_history(app, client, monkeypatch):
    from omegaApp.db import get_db
    from omegaApp.modules.dcim_client import DCIMClient

    model = planner(
        monkeypatch, app, "find_server", "/api/dcim/assets/search", {"query": "fixture"}
    )
    monkeypatch.setattr(
        DCIMClient,
        "search_asset",
        lambda *args: {"id": "A1", "name": "fixture", "private": "sensitive"},
    )
    app.config["CHAT_HISTORY_CHARS"] = 5
    result = client.post(
        "/chat/message",
        json={
            "message": "find",
            "chat_history": [{"role": "user", "content": "oldest-to-newer"}],
        },
    ).json
    assert result["result"]["data"] == {"id": "A1", "name": "fixture"}
    assert model.await_count == 2
    for call in model.await_args_list:
        assert call.args[0][-2] == {"role": "user", "content": "newer"}
    with app.app_context():
        db = get_db()
        assert (
            "sensitive"
            not in db.execute("SELECT response FROM chat_requests").fetchone()[0]
        )
        assert "A1" not in db.execute("SELECT state FROM chat_sessions").fetchone()[0]


def test_deadline_is_shared_across_model_calls_and_replayed(app, client, monkeypatch):
    import asyncio
    from uuid import uuid4

    async def slow(messages):
        await asyncio.sleep(0.08)
        return '{"name":"chat"}'

    model = AsyncMock(side_effect=slow)
    monkeypatch.setattr(app.llm_client, "generate_response", model)
    app.config["CHAT_TIMEOUT_SECONDS"] = 0.13
    headers = {"Idempotency-Key": str(uuid4())}

    def post():
        return client.post("/chat/message", json={"message": "hello"}, headers=headers)

    assert post().status_code == 504
    assert post().json["delivery"] == "timeout"
    assert model.await_count == 2


def test_busy_conversation_does_not_lock_another_turn(app, client, monkeypatch):
    from flask import g

    from omegaApp.routes.chat import lock_for

    monkeypatch.setattr(
        app.llm_client,
        "generate_response",
        AsyncMock(side_effect=['{"name":"chat"}', "ok"]),
    )
    with app.test_request_context():
        g.username = "alice"
        lock = lock_for("busy")
    with lock:

        def send(key):
            return client.post(
                "/chat/message",
                json={"message": "hello"},
                headers={"X-Conversation-Id": key},
            )

        assert send("busy").json["delivery"] == "in_progress"
        assert send("available").json["response"] == "ok"


def test_ambiguous_asset_lists_identifiers_without_guessing(app, client, monkeypatch):
    from omegaApp.modules.dcim_client import AmbiguousAsset, DCIMClient

    planner(
        monkeypatch, app, "find_server", "/api/dcim/assets/search", {"query": "rack"}
    )

    def search(*args):
        raise AmbiguousAsset(
            [{"id": "A1", "name": "rack-a"}, {"id": "B2", "name": "rack-b"}]
        )

    monkeypatch.setattr(DCIMClient, "search_asset", search)
    result = client.post("/chat/message", json={"message": "rack"}).json
    assert result["result"]["status"] == "ambiguous"
    assert "A1" in result["message"] and "B2" in result["message"]


def test_operational_queries_scope_counts_and_hide_private_fields(
    app, client, monkeypatch
):
    from omegaApp.asset_registry import observe
    from omegaApp.db import get_db

    with app.app_context(), get_db() as db:
        observe(db, "TAG1", "ucs", hostname="server", mgmt_ip="sensitive-address")
        db.execute("""INSERT INTO asset_lifecycle(asset_id,revision,state,note,actor)
                      SELECT asset_id,1,'maintenance','sensitive-lifecycle','alice' FROM assets""")
        db.execute("""INSERT INTO shift_notes(shift_date,author,body,request_key)
                      VALUES(date('now'),'alice','sensitive-handoff','key')""")
        db.executemany(
            """INSERT INTO issues(serial_number,server_name,status,description)
               VALUES (?,'server',?,'sensitive-description')""",
            [("TAG1", "open"), ("TAG1", "resolved"), ("TAG12", "open")],
        )
        db.executemany(
            """INSERT INTO automations(instance_id,user_id,status,server_name)
               VALUES (?,?,'running','sensitive-job')""",
            [("job1", "alice"), ("job2", "bob"), ("job3", "bob")],
        )

    def ask(intent, endpoint, params):
        model = planner(monkeypatch, app, intent, endpoint, params)
        response = client.post("/chat/message", json={"message": "query"})
        assert response.status_code == 200
        assert b"sensitive" not in response.data
        assert model.await_count == 2
        assert "sensitive" not in str(model.await_args_list)
        return response.json["result"]

    assert ask("shift_context", "/handoff/", {})["data"]["my_pending_jobs"] == 1
    client.environ_base["REMOTE_USER"] = "bob"
    assert ask("shift_context", "/handoff/", {})["data"]["my_pending_jobs"] == 2
    client.environ_base["REMOTE_USER"] = "reader"
    assert (
        ask("asset_state", "/api/assets", {"serial": "tag1"})["data"]["state"]
        == "maintenance"
    )
    assert (
        ask("asset_state", "/api/assets", {"serial": "unknown"})["status"] == "invalid"
    )
    assert len(ask("open_issues", "/issues/list", {"serial": "tag1"})["data"]) == 1
    assert ask("open_issues", "/issues/list", {"owner": "alice"})["status"] == "invalid"


def test_operational_queries_check_capabilities_before_dispatch(app):
    import asyncio

    from flask import g

    from omegaApp.chat_actions import available, execute

    with app.app_context():
        g.capabilities = {"chat.use"}
        for intent, endpoint in [
            ("shift_context", "/handoff/"),
            ("asset_state", "/api/assets"),
            ("open_issues", "/issues/list"),
        ]:
            assert available(intent) == []
            assert asyncio.run(execute(endpoint, {}, intent))["status"] == "error"
