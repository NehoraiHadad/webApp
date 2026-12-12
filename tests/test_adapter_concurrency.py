"""Regressions for stale responses and identity changes during a running upgrade."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import Mock

import pytest
import requests
from test_automation import draft, start
from test_automation import ucs as ucs  # noqa: PLC0414 - reuse the SDK fixture

from omegaApp.auth import DCIMTransport
from omegaApp.modules.update_firmware_server import UCSFirmwareUpgrader


def test_delayed_unauthorized_response_preserves_refreshed_token(app):
    service = DCIMTransport(
        {
            "DCIM_BASE_URL": "https://ita.invalid",
            "DCIM_USER": "worker",
            "DCIM_PASSWORD": "test",
        }
    )
    service.token = "old"
    service.expires = float("inf")
    old_requests = Barrier(2, timeout=5)
    new_request = Event()
    renewals = []

    def read(late):
        with app.app_context():
            session = service.session()

            def authenticate(*args, **kwargs):
                renewals.append(late)
                response = Mock(status_code=200)
                response.json.return_value = {"token": "fresh"}
                return response

            def request(method, url, *, headers, **kwargs):
                if headers["Authorization"] == "bearer old":
                    old_requests.wait()
                    if late:
                        assert new_request.wait(timeout=5)
                    return Mock(status_code=401)
                assert headers["Authorization"] == "bearer fresh"
                new_request.set()
                return Mock(status_code=200)

            session.post = authenticate
            session.request = request
            assert service.request("GET", "assets/search").status_code == 200
            return session

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(read, [False, True])
    assert first is not second
    assert renewals == [False]


def test_failed_patch_invalidates_token_without_repeating_mutation(app):
    service = DCIMTransport(
        {
            "DCIM_BASE_URL": "https://ita.invalid",
            "DCIM_USER": "worker",
            "DCIM_PASSWORD": "test",
        }
    )
    service.token = "old"
    service.expires = float("inf")
    response = requests.Response()
    response.status_code = 401
    session = service.session()
    session.request = Mock(return_value=response)
    with app.app_context(), pytest.raises(requests.HTTPError):
        service.asset("p", "PATCH", json=[])
    session.request.assert_called_once()
    assert service.expires == 0


@pytest.mark.parametrize("change", ["serial", "profile", "firmware"])
def test_ack_after_reassignment_never_reboots(app, client, monkeypatch, ucs, change):
    ucs.pending = True
    app.config["UCS_COMPATIBILITY_RULES"][0]["steps"] = [
        {"package": "bundle", "version": "5.0"}
    ]
    job = draft(client)
    assert start(client, job).status_code == 202

    async def acknowledge_after_change(self, job, deadline):
        if change == "serial":
            ucs.server.serial = "replacement-server"
        elif change == "profile":
            ucs.profile.pn_dn = "another-rack"
        else:
            ucs.profile.host_fw_policy_name = "unexpected-policy"

    monkeypatch.setattr(UCSFirmwareUpgrader, "await_ack", acknowledge_after_change)
    result = app.test_cli_runner().invoke(args=["automation-worker", "--once"])
    assert result.exit_code == 0, result.exception
    row = client.get("/api/automations/list").json[job["instance_id"]]
    assert row["status"] == "recovery_required"
    assert ucs.mutations == ["detach", "bundle"]


def test_parallel_ucs_writes_keep_each_profiles_own_sdk_session(app, ucs_https):
    from copy import deepcopy
    from xml.etree import ElementTree as XML

    from ucs_central_lab import PASSWORD, PROFILE, SERVER, USER, CentralLab

    from omegaApp.modules.ucs_transport import VerifiedUcscHandle
    from omegaApp.modules.update_firmware_server import AssignedServer

    commits = {}
    ready = Barrier(2, timeout=10)

    class PausedHandle(VerifiedUcscHandle):
        def commit(self):
            # Both SDK buffers contain a change before either sends its XML.
            ready.wait()
            return super().commit()

    class DualLab(CentralLab):
        def commit(self, request, response):
            pairs = request.findall("inConfigs/pair")
            if len(pairs) != 1 or len(pairs[0]) != 1:
                raise ValueError("Expected one profile per update")
            profile = pairs[0][0]
            if profile.get("srcTemplName") != "" or profile.get("dn") != pairs[0].get(
                "key"
            ):
                raise ValueError("Unexpected profile update")
            commits[request.get("cookie")] = profile.get("dn")
            XML.SubElement(response, "outConfigs").append(deepcopy(pairs[0]))
            return True

    lab = DualLab()
    host, cert = ucs_https(lab)
    app.config.update(UCS_CA_BUNDLE=cert, UCS_HANDLE_FACTORY=PausedHandle)
    targets = []
    for suffix in ("A", "B"):
        target = AssignedServer(SERVER + suffix, "serial-" + suffix, PROFILE + suffix)
        targets.append(target)
        server = lab.objects[target.dn] = deepcopy(lab.objects[SERVER])
        server.attrib.update(
            dn=target.dn, serial=target.serial, assignedToDn=target.assigned_to_dn
        )
        profile = lab.objects[target.assigned_to_dn] = deepcopy(lab.objects[PROFILE])
        profile.attrib.update(dn=target.assigned_to_dn, pnDn=target.dn)

    def detach(target):
        with app.app_context():
            upgrade = UCSFirmwareUpgrader(host, USER, PASSWORD)
            try:
                upgrade.update_template(target, "lab-template", "")
                return upgrade.handle.cookie, target.assigned_to_dn
            finally:
                upgrade.logout()

    with ThreadPoolExecutor(max_workers=2) as pool:
        expected = dict(pool.map(detach, targets))
    assert len(expected) == 2
    assert commits == expected
    assert not lab.sessions
