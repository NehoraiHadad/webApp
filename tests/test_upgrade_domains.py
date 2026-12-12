"""Parallel upgrades require positive evidence of disjoint dependencies."""

import json

import pytest

from omegaApp.asset_registry import observe
from omegaApp.db import get_db
from omegaApp.modules.upgrade_domains import domains


@pytest.fixture
def registry(app):
    app.config["UPGRADE_DOMAINS"] = {
        " tag1 ": ["Cluster: HA A", "Power:feed-a"],
        "TAG2": ["cluster:ha b", "power:feed-b"],
    }
    with app.app_context(), get_db() as db:
        for serial, rack in (("TAG1", "A1"), ("TAG2", "A2")):
            observe(db, serial, "inventory", location={"rack": rack, "room": "WEST"})
        yield db


def dell(serial):
    return {
        "serial": serial,
        "server_dn": "idrac-" + serial,
        "provider": "dell",
        "target_package": "idrac-v2",
    }


def ucs(serial, blade=1):
    return {
        "serial": serial,
        "domain": "UCS-A",
        "server_dn": f"sys/chassis-1/blade-{blade}",
        "server_type": "ComputeBlade",
        "profile_dn": "org-root/ls-" + serial,
        "template": "",
        "template_policy": None,
        "maintenance_policy": "org-root/maint-manual",
        "steps": [{"dn": "org-root/fw-release", "package": "v2"}],
    }


def resources(db, plan, *, serial=None, kind=None):
    serial = serial or plan["serial"]
    if not kind:
        kind = "dell_upgrade" if plan.get("provider") == "dell" else "server_upgrade"
    job = db.execute(
        "SELECT ? AS serial_number, ? AS automation_type, ? AS plan_json",
        (serial, kind, json.dumps(plan)),
    ).fetchone()
    before = db.total_changes
    result = domains(db, job)
    assert db.total_changes == before
    return result


def test_dell_and_cross_provider_shared_external_domains(app, registry):
    first = resources(registry, dell("TaG1"))
    assert isinstance(first, frozenset)
    assert first.isdisjoint(resources(registry, dell("TAG2")))
    assert first.isdisjoint(resources(registry, ucs("TAG2")))
    assert first & resources(registry, {**dell("TAG2"), "server_dn": "IDRAC-TAG1"})
    for dependency in ("cluster:ha   a", "POWER: Feed-A"):
        app.config["UPGRADE_DOMAINS"]["TAG2"] = [dependency]
        assert first & resources(registry, ucs("TAG2"))
    app.config["UPGRADE_DOMAINS"]["TAG2"] = ["cluster:other"]
    observe(registry, "TAG2", "inventory", location={"rack": " a1 "})
    assert first & resources(registry, ucs("TAG2"))


def test_ucs_chassis_domain_and_shared_service_objects(registry):
    blade = ucs("TAG1")
    other = ucs("TAG2", 2)
    first = resources(registry, blade)
    assert first & resources(registry, other)
    other["domain"] = "UCS-B"
    assert first.isdisjoint(resources(registry, other))
    other.update(domain="UCS-A", server_dn="central/sys/chassis-2/blade-1")
    assert first.isdisjoint(resources(registry, other))
    other.update(server_type="ComputeRackUnit", server_dn="sys/rack-unit-1")
    assert first.isdisjoint(resources(registry, other))
    assert first & resources(registry, {**other, "profile_dn": "ORG-ROOT/ls-tag1"})
    for plan in (blade, other):
        plan.update(template="common", template_policy={"dn": "org-root/ls-common"})
    assert resources(registry, blade) & resources(registry, other)


@pytest.mark.parametrize(
    "group",
    [
        None,
        [],
        "cluster:a",
        [""],
        ["cluster:"],
        ["cluster:a", 42],
        ["power:unknown"],
        ["*"],
    ],
)
def test_incomplete_review_cannot_parallelize(app, registry, group):
    app.config["UPGRADE_DOMAINS"] = {"TAG1": group}
    assert resources(registry, dell("TAG1")) is None


def test_conflicting_or_missing_inventory_and_invalid_plan(app, registry):
    plan = dell("TAG1")
    assert resources(registry, plan, serial="TAG2") is None
    assert resources(registry, plan, kind="server_upgrade") is None
    assert resources(registry, plan, kind="unknown") is None
    assert resources(registry, {**ucs("TAG1"), "server_dn": "sys/blade-1"}) is None
    assert resources(registry, {**ucs("TAG1"), "template": "shared"}) is None
    assert resources(registry, {**ucs("TAG1"), "template": None}) is None
    app.config["UPGRADE_DOMAINS"]["TAG1"] = ["cluster:other"]
    assert resources(registry, plan) is None
    del app.config["UPGRADE_DOMAINS"]["TAG1"]
    for location in ("{}", "bad json", "null", '{"rack":"N/A"}'):
        registry.execute("UPDATE assets SET location=?", (location,))
        assert resources(registry, plan) is None
    for status in ("missing", "conflict"):
        registry.execute(
            "UPDATE assets SET location=?, status=?", ('{"rack":"a1"}', status)
        )
        assert resources(registry, plan) is None
    registry.execute("DELETE FROM asset_history")
    registry.execute("DELETE FROM assets")
    assert resources(registry, plan) is None


def test_absent_policy_and_damaged_or_wrong_provider_binding(app, registry):
    for config in (None, {}, {"OTHER": ["cluster:A"]}, "not a mapping"):
        app.config["UPGRADE_DOMAINS"] = config
        assert resources(registry, dell("TAG1")) is None
    app.config["UPGRADE_DOMAINS"] = {"TAG1": ["cluster:a"]}
    for raw in ("", "[]", "{", "null", None):
        job = {
            "serial_number": "TAG1",
            "automation_type": "dell_upgrade",
            "plan_json": raw,
        }
        assert domains(registry, job) is None
    observe(registry, "TAG1", "ucs", ucs_dn="sys/chassis-2/blade-1")
    assert resources(registry, dell("TAG1")) is None
    assert resources(registry, ucs("TAG1")) is None
    plan = {**ucs("TAG1"), "server_dn": "sys/chassis-2/blade-1"}
    assert resources(registry, plan)
