"""Test the asset-property fallback against an isolated IT Advisor TLS endpoint."""

import json
from dataclasses import replace

import pytest
from test_ita_write import ita as ita  # noqa: PLC0414 - shared HTTPS fixture

from omegaApp.security import IntegrationWriteDisabled
from omegaApp.work.model import Task, WorkError
from omegaApp.work.property import PropertyOrders

FIELD = "Omega/Work~1"
MARKER = "ow-" + "a" * 32
ORDER = Task("", "OPS-1", "פירוק שרת", "open", "ABC", "team1", "", MARKER, "")


@pytest.fixture
def orders(app, ita):
    app.config["WORK_DCIM"] = {
        "property": FIELD,
        "assets": ["server1"],
        "writable": True,
    }
    ita.server["customProperties"][FIELD] = {"value": "[]"}
    return PropertyOrders(app.config)


def patches(ita):
    return [entry for entry in ita.requests if entry[0] == "PATCH"]


def test_create_update_and_reconcile(orders, ita):
    assert orders.scan() == []
    first = orders.create(ORDER)
    assert first.ref == "server1:OPS-1"
    assert orders.create(ORDER) == first
    other = orders.create(
        replace(ORDER, key="OPS-2", parent=first.ref, token="ow-" + "b" * 32)
    )
    assert other.parent == first.ref
    assert orders.read(first.ref) == first
    changed = orders.update(
        first, replace(first, title="New title", status="in_progress", assignee="team2")
    )
    assert changed.title == "New title" and changed.assignee == "team2"
    assert orders.scan() == [changed, other]
    assert ita.server["customProperties"]["Bundle"] == {"value": "4.0"}
    assert len(patches(ita)) == 3
    for _, _, headers, payload in patches(ita):
        assert headers["If-Match"] == '"revision-1"'
        assert len(payload) == 1
        assert payload[0]["op"] == "add"
        assert payload[0]["path"] == "/customProperty/Omega~1Work~01"
    with pytest.raises(WorkError):
        orders.update(first, replace(first, status="done"))
    assert len(patches(ita)) == 3


def test_read_external_entry_and_detect_removal(orders, ita):
    row = {"id": "WO1", "title": "Install", "status": "open"}
    field = ita.server["customProperties"]
    field[FIELD] = json.dumps([row])
    (item,) = orders.scan()
    assert item.ref == "server1:WO1" and not item.token
    field[FIELD] = "[]"
    with pytest.raises(WorkError):
        orders.update(item, replace(item, title="Renamed"))
    with pytest.raises(WorkError):
        orders.read(item.ref)
    assert not patches(ita)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "null",
        "invalid",
        "[1]",
        "{}",
        " " * 65537,
        '[{"id":"one","title":"a","status":"open","status":"done"}]',
        '[{"id":"one","title":"a","status":"open","parent":"missing"}]',
        '[{"id":"one","title":"a","status":"open","extra":1}]',
        '[{"id":"one","title":"a","status":"other"}]',
        '[{"id":"one","title":"a","status":"open","token":"other"}]',
        '[{"id":"one","title":"a","status":"open"},{"id":"one","title":"b","status":"done"}]',
    ],
)
def test_malformed_list_is_never_replaced(orders, ita, raw):
    ita.server["customProperties"][FIELD] = raw
    with pytest.raises(WorkError):
        orders.create(ORDER)
    assert not patches(ita)


def test_scope_and_write_controls(app, orders, ita):
    with pytest.raises(WorkError):
        orders.read("another:WO1")
    with pytest.raises(WorkError):
        orders.create(replace(ORDER, serial="OTHER"))
    with pytest.raises(WorkError):
        orders.create(replace(ORDER, parent="another:WO1"))
    with pytest.raises(WorkError):
        orders.create(replace(ORDER, token=""))
    options = app.config["WORK_DCIM"]
    del options["writable"]
    with pytest.raises(WorkError):
        PropertyOrders(app.config).create(ORDER)
    app.config["DCIM_WRITE_ENABLED"] = False
    with pytest.raises(IntegrationWriteDisabled):
        orders.create(ORDER)
    for prop in ("bundle", "BIOS/Rev~"):
        options["property"] = prop
        with pytest.raises(WorkError):
            PropertyOrders(app.config)
    assert not patches(ita)


def test_strong_etag_and_confirmation_required(orders, ita, monkeypatch):
    import omegaApp.work.property as mirror

    original = mirror.transport().asset

    def weak(*args, **kwargs):
        response = original(*args, **kwargs)
        response.headers["ETag"] = 'W/"weak"'
        return response

    monkeypatch.setattr(mirror.transport(), "asset", weak)
    with pytest.raises(WorkError, match="ETag"):
        orders.create(ORDER)
    assert not patches(ita)
    monkeypatch.setattr(mirror.transport(), "asset", original)
    ita.status = 412
    with pytest.raises(WorkError, match="השתנתה"):
        orders.create(ORDER)
    assert len(patches(ita)) == 1
    ita.status, ita.apply = 204, False
    with pytest.raises(WorkError, match="לא ניתן לאמת"):
        orders.create(ORDER)
    assert len(patches(ita)) == 2


def test_duplicated_serial_blocks_creation(orders, ita, monkeypatch):
    orders.assets = ("server1", "server2")
    original = orders._fetch
    monkeypatch.setattr(
        orders, "_fetch", lambda asset: replace(original("server1"), asset=asset)
    )
    with pytest.raises(WorkError, match="כפול"):
        orders.create(ORDER)
    assert not patches(ita)
