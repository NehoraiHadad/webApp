"""Cloud and Data Center work order contracts against a loopback TLS site."""

import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from omegaApp.security import IntegrationWriteDisabled
from omegaApp.work.jira import JiraOrders
from omegaApp.work.model import WorkError

MARKER = "ow-" + "a" * 32


@pytest.fixture
def jira_orders(app, local_https, monkeypatch, request):
    mode = getattr(request, "param", "cloud")
    cloud = mode == "cloud"
    platform = "/rest/api/3" if cloud else "/rest/api/2"
    identity = "accountId" if cloud else "name"
    transitions = {"open": "11", "in_progress": "21", "done": "31"}
    states = {"11": "new", "21": "indeterminate", "31": "done"}
    lab = SimpleNamespace(
        issues={},
        calls=[],
        searches=[],
        page_size=2,
        states=states,
        incomplete=False,
        ignore_edit=False,
    )
    now = datetime(2026, 1, 1, tzinfo=UTC)

    def modified():
        nonlocal now
        now += timedelta(seconds=1)
        return now.isoformat()

    def entry(
        ref,
        title="Remove server",
        serial="ABC",
        assignee="account1",
        parent="",
        token="",
        category="new",
    ):
        ref = str(ref)
        fields = {
            "project": {"key": "OPS", "id": "10000"},
            "issuetype": {
                "id": "10002" if parent else "10001",
                "subtask": bool(parent),
            },
            "summary": title,
            "labels": [token] if token else [],
            "customfield_12345": serial or None,
            "assignee": {identity: assignee} if assignee else None,
            "status": {"statusCategory": {"key": category}},
            "updated": modified(),
        }
        if parent:
            fields["parent"] = {"id": str(parent)}
        item = {"id": ref, "key": "OPS-" + ref, "fields": fields}
        lab.issues[ref] = item
        return item

    lab.entry = entry

    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, value=None):
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            if value is not None:
                self.wfile.write(json.dumps(value).encode())

        def search(self, query):
            lab.searches.append(query)
            rows = list(lab.issues.values())
            marker = re.search(r'labels = "([^"]+)"', query["jql"][0])
            if marker:
                rows = [row for row in rows if marker[1] in row["fields"]["labels"]]
            start = int(query.get("nextPageToken" if cloud else "startAt", ["0"])[0])
            items = rows[start : start + lab.page_size]
            next_offset = start + len(items)
            result = {"issues": items}
            if cloud:
                result["isLast"] = next_offset >= len(rows) and not lab.incomplete
                if next_offset < len(rows):
                    result["nextPageToken"] = str(next_offset)
            else:
                result.update(startAt=start, total=len(rows) + int(lab.incomplete))
            self.reply(200, result)

        def dispatch(self):
            parsed = urlsplit(self.path)
            path = parsed.path
            body = (
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.headers.get("Content-Length")
                else None
            )
            lab.calls.append((self.command, path, body))
            if not self.headers.get("Authorization", "").startswith(
                "Basic " if cloud else "Bearer "
            ):
                return self.reply(401)
            if (
                path == platform + ("/search/jql" if cloud else "/search")
                and self.command == "GET"
            ):
                return self.search(parse_qs(parsed.query))
            if path == platform + "/issue" and self.command == "POST":
                data = body["fields"]
                ref = str(max(map(int, lab.issues), default=100) + 1)
                item = entry(
                    ref,
                    title=data["summary"],
                    serial=data.get("customfield_12345", ""),
                    assignee=(data["assignee"] or {}).get(
                        "id" if cloud else "name", ""
                    ),
                    parent=data.get("parent", {}).get("id", ""),
                    token=data["labels"][0],
                )
                return self.reply(201, {"id": ref, "key": item["key"]})
            match = re.fullmatch(platform + r"/issue/([0-9]+)(/transitions)?", path)
            if not match or match[1] not in lab.issues:
                return self.reply(404)
            issue = lab.issues[match[1]]
            if self.command == "GET":
                if not match[2]:
                    return self.reply(200, issue)
                return self.reply(
                    200,
                    {
                        "transitions": [
                            {"id": key, "to": {"statusCategory": {"key": value}}}
                            for key, value in lab.states.items()
                        ]
                    },
                )
            if self.command == "PUT" and not match[2]:
                if not lab.ignore_edit:
                    issue["fields"].update(body["fields"])
            elif self.command == "POST" and match[2]:
                issue["fields"]["status"]["statusCategory"]["key"] = lab.states[
                    body["transition"]["id"]
                ]
            else:
                return self.reply(400)
            issue["fields"]["updated"] = modified()
            return self.reply(204)

        do_GET = do_POST = do_PUT = dispatch

        def log_message(self, *args):
            pass

    port, ca = local_https(Handler, name="localhost")
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("CURL_CA_BUNDLE", raising=False)
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1")
    app.config.update(
        JIRA_DEPLOYMENT=mode,
        JIRA_SERVER=f"https://localhost:{port}",
        JIRA_CA=ca,
        JIRA_EMAIL="test@example.invalid",
        JIRA_API_TOKEN="lab",
        JIRA_WRITE_ENABLED=True,
        WORK_JIRA={
            "project": "OPS",
            "type": "10001",
            "subtask_type": "10002",
            "serial_field": "customfield_12345",
            "transitions": transitions,
        },
    )
    return lab


@pytest.mark.parametrize("jira_orders", ["cloud", "data_center"], indirect=True)
def test_snapshot_hierarchy_create_replay_and_workflow(app, jira_orders):
    lab = jira_orders
    issue = lab.entry(101)
    issue["fields"]["parent"] = {"id": "90"}  # Epic of a regular task
    lab.entry(102, parent="101", category="indeterminate")
    lab.entry(103, title="Inventory updated", category="done", assignee="")
    with app.app_context():
        adapter = JiraOrders(app.config)
        try:
            root, child, completed = adapter.scan()
            assert (root.ref, root.parent, root.serial, root.assignee) == (
                "101",
                "",
                "ABC",
                "account1",
            )
            assert (child.parent, child.status) == ("101", "in_progress")
            assert (completed.parent, completed.status, completed.assignee) == (
                "",
                "done",
                "",
            )
            assert len(lab.searches) == 2
            for search in lab.searches:
                assert (
                    'project = "OPS" AND issuetype IN (10001, 10002)'
                    in search["jql"][0]
                )
                assert "customfield_12345" in search["fields"][0]
            desired = replace(
                child,
                ref="",
                key="",
                revision="",
                title="פירוק שרת",
                token=MARKER,
                status="open",
            )
            ticket = adapter.create(desired)
            assert (
                ticket.ref == "104"
                and ticket.parent == root.ref
                and ticket.token == MARKER
            )
            assert ticket == adapter.create(desired)
            mutations = [call for call in lab.calls if call[0] != "GET"]
            assert len(mutations) == 1
            payload = mutations[0][2]["fields"]
            assert payload["parent"] == {"id": "101"}
            assert payload["issuetype"] == {"id": "10002"}
            identity = "accountId" if adapter.rest.cloud else "name"
            assert payload["assignee"] == {
                "id" if adapter.rest.cloud else "name": "account1"
            }
            target = replace(
                ticket, title="Reconcile asset", assignee="account2", status="done"
            )
            final = adapter.update(ticket, target)
            assert (
                final == replace(target, revision=final.revision)
                and final.revision != ticket.revision
            )
            edits = [call for call in lab.calls if call[0] == "PUT"]
            assert len(edits) == 1
            assert edits[0][2] == {
                "fields": {
                    "summary": "Reconcile asset",
                    "assignee": {identity: "account2"},
                }
            }
            assert [
                call[2]
                for call in lab.calls
                if call[0] == "POST" and call[1].endswith("/transitions")
            ] == [{"transition": {"id": "31"}}]
            assert adapter.update(final, replace(final, assignee="")).assignee == ""
        finally:
            adapter.close()


@pytest.mark.parametrize("jira_orders", ["cloud", "data_center"], indirect=True)
def test_reject_partial_pages_out_of_scope_and_stale_changes(app, jira_orders):
    lab = jira_orders
    issue = lab.entry("101")
    with app.app_context():
        adapter = JiraOrders(app.config)
        try:
            lab.incomplete = True
            with pytest.raises(WorkError):
                adapter.scan()
            lab.incomplete = False
            before = adapter.read("101")
            for field, bad in [
                ("project", {"key": "OTHER"}),
                ("issuetype", {"id": "10000", "subtask": False}),
                ("labels", [MARKER, MARKER]),
                ("assignee", {"displayName": "Unmapped"}),
                ("customfield_12345", {"value": "ABC"}),
            ]:
                original = issue["fields"][field]
                issue["fields"][field] = bad
                with pytest.raises(WorkError):
                    adapter.scan()
                issue["fields"][field] = original
            lab.states["31"] = "indeterminate"
            with pytest.raises(WorkError):
                adapter.update(before, replace(before, status="done", title="Changed"))
            issue["fields"]["summary"] = "Concurrent edit"
            with pytest.raises(WorkError):
                adapter.update(before, replace(before, title="Overwritten"))
            with pytest.raises(WorkError):
                adapter.create(
                    replace(before, parent="101", serial="OTHER", token=MARKER)
                )
            lab.entry(102, token=MARKER)
            lab.entry(103, token=MARKER)
            with pytest.raises(WorkError):
                adapter.create(replace(before, token=MARKER))
            app.config["JIRA_WRITE_ENABLED"] = False
            with pytest.raises(IntegrationWriteDisabled):
                adapter.create(before)
            with pytest.raises(IntegrationWriteDisabled):
                adapter.update(before, before)
            assert all(method == "GET" for method, *_ in lab.calls)
        finally:
            adapter.close()


def test_unconfirmed_edit_never_dispatches_transition(app, jira_orders):
    lab = jira_orders
    lab.entry(101)
    lab.ignore_edit = True
    with app.app_context():
        adapter = JiraOrders(app.config)
        try:
            before = adapter.read("101")
            with pytest.raises(WorkError):
                adapter.update(
                    before, replace(before, title="New title", status="done")
                )
            assert [method for method, *_ in lab.calls if method != "GET"] == ["PUT"]
        finally:
            adapter.close()


def test_intent_hook_runs_after_read_checks_before_each_mutation(app, jira_orders):
    jira_orders.entry("101")
    observed = []

    def writes():
        return [method for method, *_ in jira_orders.calls if method != "GET"]

    with app.app_context():
        adapter = JiraOrders(app.config)
        adapter.before_write = lambda: observed.append(writes())
        try:
            root = adapter.read("101")
            desired = replace(root, ref="", token=MARKER, parent=root.ref)
            issue = adapter.create(desired)
            assert adapter.create(desired) == issue
            with pytest.raises(WorkError):
                adapter.update(
                    replace(issue, revision="stale"), replace(issue, status="done")
                )
            assert observed == [[]]
            adapter.update(issue, replace(issue, title="Verified", status="done"))
            assert observed == [[], ["POST"], ["POST", "PUT"]]
            assert writes() == ["POST", "PUT", "POST"]
        finally:
            adapter.close()


@pytest.mark.parametrize("jira_orders", ["cloud", "data_center"], indirect=True)
def test_extended_types_obey_project_and_subtask_metadata(app, jira_orders):
    root = jira_orders.entry("101", title="Site review", serial="")["fields"]
    child = jira_orders.entry(
        "102", title="Update documentation", parent="101", serial=""
    )["fields"]
    root["issuetype"]["id"] = "11001"
    child["issuetype"]["id"] = "11002"
    del root["customfield_12345"]
    config = app.config["WORK_JIRA"]
    with app.app_context():
        config["additional_types"] = ["11001", "11002"]
        adapter = JiraOrders(app.config)
        try:
            parent, step = adapter.scan()
            assert parent.serial == "" and step.parent == parent.ref
            assert (
                "issuetype IN (10001, 10002, 11001, 11002)"
                in jira_orders.searches[-1]["jql"][0]
            )
        finally:
            adapter.close()
        config.pop("additional_types")
        config["all_types"] = True
        adapter = JiraOrders(app.config)
        try:
            assert len(adapter.scan()) == 2
            assert jira_orders.searches[-1]["jql"] == [
                'project = "OPS" ORDER BY key ASC'
            ]
            root["project"]["key"] = "OTHER"
            with pytest.raises(WorkError):
                adapter.scan()
            root["project"]["key"] = "OPS"
            del child["issuetype"]["subtask"]
            with pytest.raises(WorkError):
                adapter.scan()
        finally:
            adapter.close()
        for bad in [
            {"all_types": "true"},
            {"additional_types": ["11001"]},
            {"all_types": False, "additional_types": ["bad"]},
        ]:
            config.update(bad)
            with pytest.raises(WorkError):
                JiraOrders(app.config)


def test_workflow_overrides_are_specific_to_the_issue_type(app, jira_orders):
    fields = jira_orders.entry("101", title="Policy review")["fields"]
    fields["issuetype"]["id"] = "11001"
    jira_orders.states["90"] = "done"
    app.config["WORK_JIRA"].update(
        all_types=True, transitions_by_type={"11001": {"done": "90"}}
    )
    with app.app_context():
        adapter = JiraOrders(app.config)
        try:
            before = adapter.read("101")
            with pytest.raises(WorkError):
                adapter.update(before, replace(before, status="in_progress"))
            completed = adapter.update(before, replace(before, status="done"))
            assert completed.status == "done"
            assert [
                body for method, _, body in jira_orders.calls if method == "POST"
            ] == [{"transition": {"id": "90"}}]
        finally:
            adapter.close()
