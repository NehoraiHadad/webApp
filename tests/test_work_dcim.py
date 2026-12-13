"""Operator-supplied test contract. Paths are synthetic, not a vendor default."""

import json
from dataclasses import replace
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest

from omegaApp.auth import DCIMTransport
from omegaApp.work.dcim import DcimOrders
from omegaApp.work.model import Task, WorkError


def _specification(path):
    query = [{"in": "query", "name": name} for name in ("team", "limit", "offset")]
    body = {"requestBody": {"content": {"application/json": {}}}}
    return {
        path: {"get": {"parameters": query}, "post": body},
        path + "/{orderId}": {"get": {}, "patch": body},
    }


@pytest.fixture
def dcim_orders(app, local_https, tmp_path):
    spec = tmp_path / "ita-orders.json"
    routes = {
        "/assets/search": {"get": {"parameters": [{"in": "query", "name": "limit"}]}},
        **_specification("/work-orders"),
        **_specification("/work-tasks"),
    }
    spec.write_text(json.dumps({"openapi": "3.0.3", "paths": routes}))
    settings = {
        "orders": "/work-orders",
        "scope": {"team": "ops"},
        "fields": {
            "ref": "id",
            "key": "number",
            "title": "title",
            "status": "state",
            "serial": "serial",
            "assignee": "ownerId",
            "parent": "orderId",
            "token": "externalRef",
            "revision": "version",
        },
        "states": {"open": "New", "in_progress": "Active", "done": "Closed"},
        "writable": True,
    }
    lab = SimpleNamespace(
        rows={},
        children={},
        settings=settings,
        spec=spec,
        writes=[],
        queries=[],
        etags=True,
        race=False,
        ignore=False,
        truncate=False,
    )

    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, data=None, etag=None):
            self.send_response(code)
            if data is not None:
                self.send_header("Content-Type", "application/json")
            if lab.etags and etag:
                self.send_header("ETag", etag)
            self.end_headers()
            if data is not None:
                self.wfile.write(json.dumps(data).encode())

        def dispatch(self):
            path, _, query = self.path.partition("?")
            body = (
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.command != "GET"
                else None
            )
            if path == "/api/current/authentication" and body == {
                "userName": "ops",
                "password": "fixture",
            }:
                return self.reply(200, {"token": "verified"})
            if self.headers.get("Authorization") != "bearer verified":
                return self.reply(401)
            route, _, ref = path.removeprefix("/api/current/").partition("/")
            if route not in {"work-orders", "work-tasks"}:
                return self.reply(404)
            rows = lab.children if route == "work-tasks" else lab.rows
            if self.command == "POST" and not ref:
                ref = str(max([int(key) for key in rows if key.isdigit()] + [0]) + 1)
                lab.writes.append(("POST", ref, body))
                rows[ref] = {**body, "id": ref, "number": "WO-" + ref, "version": 1}
                if lab.ignore:
                    rows[ref].pop("externalRef", None)
                return self.reply(201, {"id": ref})
            if not ref:
                params = parse_qs(query)
                lab.queries.append(params)
                offset = int(params["offset"][0])
                return self.reply(
                    200,
                    {
                        "items": []
                        if lab.truncate
                        else list(rows.values())[offset : offset + 1],
                        "total": len(rows),
                    },
                )
            if ref not in rows:
                return self.reply(404)
            row = rows[ref]
            etag = '"' + str(row["version"]) + '"'
            if self.command == "GET":
                return self.reply(200, row, etag)
            if lab.race or self.headers.get("If-Match") != etag:
                return self.reply(412)
            lab.writes.append(("PATCH", ref, body))
            if not lab.ignore:
                row.update(body)
                row["version"] += 1
            return self.reply(204)

        do_GET = do_POST = do_PATCH = dispatch

        def log_message(self, *args):
            pass

    port, ca = local_https(Handler)
    app.config.update(
        DCIM_BASE_URL=f"https://127.0.0.1:{port}",
        DCIM_CA=ca,
        DCIM_OPENAPI_FILE=str(spec),
        DCIM_WRITE_ENABLED=True,
        DCIM_USER="ops",
        DCIM_PASSWORD="fixture",
        WORK_DCIM=settings,
    )
    app.extensions["dcim_transport"] = DCIMTransport(app.config)
    return lab


def _task(i=1, parent=""):
    return Task(
        "", "", f"Inspect {i}", "open", "TAG7", "ops-user", parent, f"ow-{i:032x}", ""
    )


def test_work_orders_scan_create_update(app, dcim_orders):
    with app.app_context():
        client = DcimOrders(app.config)
        root = client.create(_task())
        child = client.create(_task(2, root.ref))
        assert client.scan() == [root, child]
        assert dcim_orders.queries == [
            {"team": ["ops"], "offset": [str(offset)], "limit": ["100"]}
            for offset in [0, 1]
        ]
        desired = replace(
            child, assignee="", status="in_progress", title="Inspect the server"
        )
        changed = client.update(child, desired)
        assert changed == replace(desired, revision="2")
        assert client.update(changed, changed) == changed
        assert dcim_orders.writes[-1] == (
            "PATCH",
            child.ref,
            {"ownerId": None, "title": "Inspect the server", "state": "Active"},
        )
        assert len(dcim_orders.writes) == 3
        assert client.read(root.ref) == root


def test_disjoint_collections_can_have_same_id(app, dcim_orders):
    dcim_orders.settings["tasks"] = "/work-tasks"
    with app.app_context():
        client = DcimOrders(app.config)
        root = client.create(_task())
        child = client.create(_task(2, root.ref))
        assert root.ref == child.parent == "order:1" and child.ref == "task:1"
        assert dcim_orders.children["1"]["orderId"] == "1"
        assert client.scan() == [root, child]
        with pytest.raises(WorkError):
            client.create(_task(3, child.ref))
        assert len(dcim_orders.writes) == 2


def test_contract_requires_scoped_work_routes_and_unique_fields(app, dcim_orders):
    for overrides in (
        {"orders": "https://not-configured.invalid/work-orders"},
        {"orders": "/assets/search"},
        {"orders": "/../work-orders"},
        {"orders": "/orders"},
        {"scope": {}},
        {"scope": {"unavailable": "ops"}},
        {"states": {"open": "open", "done": "open", "in_progress": "active"}},
        {"fields": {**dcim_orders.settings["fields"], "title": "team"}},
    ):
        with pytest.raises(WorkError):
            DcimOrders(
                {**app.config, "WORK_DCIM": {**dcim_orders.settings, **overrides}}
            )
    with app.app_context():
        client = DcimOrders(app.config)
        for value in (".", "..", "../assets", "..%2F", "a/b", "//external", "?other=1"):
            with pytest.raises(WorkError):
                client.read(value)
    assert not dcim_orders.writes


def test_contract_permits_read_only_export_without_writes(app, dcim_orders):
    spec = json.loads(dcim_orders.spec.read_text())
    del spec["paths"]["/work-orders"]["post"]
    dcim_orders.spec.write_text(json.dumps(spec))
    with pytest.raises(WorkError):
        DcimOrders(app.config)
    del dcim_orders.settings["writable"]
    with app.app_context():
        client = DcimOrders(app.config)
        assert client.scan() == []
        with pytest.raises(WorkError):
            client.create(_task())
    assert not dcim_orders.writes


def test_scoped_records_and_complete_pages_only(app, dcim_orders):
    with app.app_context():
        client = DcimOrders(app.config)
        root = client.create(_task())
        dcim_orders.truncate = True
        with pytest.raises(WorkError):
            client.scan()
        dcim_orders.truncate = False
        dcim_orders.rows[root.ref]["team"] = "other"
        with pytest.raises(WorkError):
            client.read(root.ref)
        with pytest.raises(WorkError):
            client.scan()
        with pytest.raises(WorkError):
            client.update(root, replace(root, status="done"))
    assert len(dcim_orders.writes) == 1


def test_concurrency_and_correlation_guards(app, dcim_orders):
    with app.app_context():
        client = DcimOrders(app.config)
        root = client.create(_task())
        target = replace(root, status="done")
        for changes in ({"token": ""}, {"parent": "other"}, {"ref": "2"}):
            with pytest.raises(WorkError):
                client.update(root, replace(target, **changes))
        dcim_orders.race = True
        with pytest.raises(WorkError):
            client.update(root, target)
        dcim_orders.race = False
        dcim_orders.etags = False
        with pytest.raises(WorkError):
            client.update(root, target)
        dcim_orders.etags = True
        dcim_orders.rows[root.ref]["version"] += 1
        with pytest.raises(WorkError):
            client.update(root, target)
    assert len(dcim_orders.writes) == 1


def test_mutations_require_readback_and_creations_require_marker(app, dcim_orders):
    with app.app_context():
        client = DcimOrders(app.config)
        root = client.create(_task())
        dcim_orders.ignore = True
        with pytest.raises(WorkError):
            client.update(root, replace(root, status="done"))
        with pytest.raises(WorkError):
            client.create(_task(2))
        assert len(dcim_orders.writes) == 3


def test_global_dcim_write_gate(app, dcim_orders):
    from omegaApp.security import IntegrationWriteDisabled

    app.config["DCIM_WRITE_ENABLED"] = False
    with app.app_context():
        client = DcimOrders(app.config)
        with pytest.raises(IntegrationWriteDisabled):
            client.create(_task())
        assert not dcim_orders.writes


def test_paging_limit_and_incomplete_projection(app, dcim_orders):
    spec = json.loads(dcim_orders.spec.read_text())
    limit = spec["paths"]["/work-orders"]["get"]["parameters"][1]
    limit["schema"] = {"type": "integer", "maximum": 7}
    dcim_orders.spec.write_text(json.dumps(spec))
    with app.app_context():
        client = DcimOrders(app.config)
        root = client.create(_task())
        assert client.scan() == [root]
        assert dcim_orders.queries[0]["limit"] == ["7"]
        del dcim_orders.rows[root.ref]["ownerId"]
        with pytest.raises(WorkError):
            client.scan()
        with pytest.raises(WorkError):
            client.read(root.ref)
