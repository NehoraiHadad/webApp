import asyncio
import time
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice

from flask import current_app

from omegaApp.automation_journal import heartbeat, record_event
from omegaApp.db import get_db
from omegaApp.logger_manager import LoggerManager
from omegaApp.security import require_integration_write

from .firmware import (
    RecoveryRequired,
    ReviewRequired,
    StopRequested,
    validate_approval,
)
from .ucs_plan import (
    build_plan,
    component_readings,
    get_firmware_version,
    server_matches,
    verify_health,
)
from .ucs_transport import VerifiedUcscHandle

logger = LoggerManager().get_logger()


@dataclass(frozen=True)
class AssignedServer:
    """Identity from the approved plan, independent of mutable SDK resources."""

    dn: str
    serial: str
    assigned_to_dn: str


def make_handle(hostname, username, password):
    factory = current_app.config.get("UCS_HANDLE_FACTORY")
    if factory is None and current_app.config.get("USE_FIXTURES"):
        raise ReviewRequired(
            "Fixture inventory has no configured UCS upgrade simulator"
        )
    return (factory or VerifiedUcscHandle)(hostname, username, password)


@contextmanager
def inventory_handle():
    handle = make_handle(
        current_app.config["IP_CENTRAL"],
        current_app.config["USER_NAME_CENTRAL"],
        current_app.config["PASSWORD_CENTRAL"],
    )
    if not handle.login():
        raise ConnectionError("UCS login failed")
    try:
        yield handle
    finally:
        handle.logout()


def lookup_server(criteria, query):
    with inventory_handle() as handle:
        # Bound the follow-up profile and firmware reads for broad location queries.
        limit = 20
        matches = list(islice(server_matches(handle, criteria, query), limit + 1))
        if not matches:
            return {"status": "not_found", "response": "לא נמצא שרת"}
        if len(matches) > limit:
            return {
                "status": "invalid",
                "response": "נמצאו שרתים רבים. יש לצמצם את החיפוש לפי שם או מספר סידורי",
            }
        servers = [server_details(handle, kind, server) for kind, server in matches]
        if len(servers) > 1:
            return {
                "status": "success",
                "data": servers,
                "response": f"נמצאו {len(servers)} שרתים. יש לבחור שרת לפי מספר סידורי",
            }
        return {
            "status": "success",
            "data": servers[0],
            "response": f"מצאתי את השרת {servers[0]['name']}",
        }


def server_details(handle, kind, server):
    data = {
        key: getattr(server, key)
        for key in ("serial", "dn", "name", "usr_lbl", "local_id")
    }
    data.update(
        ls_dn=server.assigned_to_dn,
        id=server.server_id if kind == "ComputeBlade" else server.id,
        version=get_firmware_version(handle, server.dn),
        domain=get_domain_name(handle, server.assigned_to_dn),
    )
    return data


def get_domain_name(handle, server_ls_dn):
    profile = handle.query_dn(server_ls_dn) if server_ls_dn else None
    return getattr(profile, "domain", None)


def get_firmware_list():
    with inventory_handle() as handle:
        return [
            {
                key: getattr(package, key)
                for key in ("dn", "name", "blade_bundle_version", "rack_bundle_version")
            }
            for package in handle.query_classid(class_id="FirmwareComputeHostPack")
        ]


class UCSFirmwareUpgrader:
    def __init__(self, hostname, username, password):
        self.handle = make_handle(hostname, username, password)
        self.login()

    def login(self):
        if not self.handle.login():
            raise ConnectionError("UCS login failed")

    def logout(self):
        self.handle.logout()

    def assigned_profile(self, server):
        live = self.handle.query_dn(server.dn)
        profile = self.handle.query_dn(server.assigned_to_dn)
        if (
            live is None
            or live.dn != server.dn
            or live.serial != server.serial
            or live.assigned_to_dn != server.assigned_to_dn
            or profile is None
            or profile.dn != server.assigned_to_dn
            or profile.pn_dn != server.dn
        ):
            raise ReviewRequired("Physical server or assigned profile changed")
        return profile

    def update_template(self, server, expected, target):
        profile = self.assigned_profile(server)
        if (profile.src_templ_name or "") != expected:
            raise ReviewRequired("Profile association or template changed")
        profile.src_templ_name = target
        self.handle.set_mo(profile)
        self.handle.commit()

    def upgrade_server(self, server, firmware_version):
        profile = self.assigned_profile(server)
        if profile.src_templ_name:
            raise ReviewRequired("Assigned service profile or template changed")
        profile.host_fw_policy_name = firmware_version
        self.handle.add_mo(profile, modify_present=True)
        self.handle.commit()

    def restart_server(self, server):
        # LsmaintAck is the "ack" child of this specific LsServer in the UCS SDK.
        ack = self.handle.query_dn(f"{server.assigned_to_dn}/ack")
        if ack is None or getattr(ack, "oper_state", None) != "waiting-for-user":
            raise RecoveryRequired(
                "No maintenance acknowledgement for the assigned service profile"
            )
        ack.admin_state = "trigger-immediate"
        self.handle.set_mo(ack)
        self.handle.commit()

    def check_stop(self, job_id):
        row = (
            get_db()
            .execute("SELECT status FROM automations WHERE instance_id=?", (job_id,))
            .fetchone()
        )
        if row is None or row["status"] != "running":
            raise StopRequested()

    def validated_plan(self, job):
        plan = build_plan(self.handle, job)
        validate_approval(job, plan)
        return plan

    def journal(self, job, phase, message):
        with get_db() as db:
            record_event(db, job, phase, message)

    def mutate(self, job, phase, message, operation, *args):
        require_integration_write("ucs")
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            if phase != "restore_template":
                self.check_stop(job)
            record_event(db, job, phase + "_intent", message)
        try:
            operation(*args)
            self.journal(job, phase + "_accepted", message)
        except Exception as exc:
            raise RecoveryRequired(f"UCS outcome uncertain during {phase}") from exc

    async def await_ack(self, job, deadline):
        with get_db() as db:
            db.execute(
                "UPDATE automations SET maintenance_ack_by=NULL WHERE instance_id=?",
                (job,),
            )
            record_event(
                db,
                job,
                "awaiting_ack",
                "Operator approval required for the pending reboot",
            )
        while True:
            self.check_stop(job)
            if time.monotonic() >= deadline:
                raise RecoveryRequired("Maintenance acknowledgement deadline exceeded")
            with get_db() as db:
                db.execute(
                    "UPDATE automations SET heartbeat_at=? WHERE instance_id=?",
                    (int(time.time()), job),
                )
                row = db.execute(
                    "SELECT maintenance_ack_by FROM automations WHERE instance_id=?",
                    (job,),
                ).fetchone()
            if row["maintenance_ack_by"]:
                return
            await asyncio.sleep(5)

    async def wait_for_bundle(self, job_id, server, version, package):
        deadline = time.monotonic() + current_app.config.get("FIRMWARE_TIMEOUT", 3600)
        restarted = False
        while get_firmware_version(self.handle, server.dn) != version:
            self.check_stop(job_id)
            if time.monotonic() >= deadline:
                raise RecoveryRequired("Timed out waiting for the target firmware")
            heartbeat(job_id)
            state = self.handle.query_dn(server.assigned_to_dn).oper_state
            if "fail" in str(state).lower():
                raise RecoveryRequired("Hardware reported a firmware failure")
            if state == "pending-reboot" and not restarted:
                await self.await_ack(job_id, deadline)
                self.check_stop(job_id)
                profile = self.assigned_profile(server)
                if profile.src_templ_name or profile.host_fw_policy_name != package:
                    raise RecoveryRequired(
                        "Firmware policy changed during operator approval"
                    )
                if profile.oper_state == "pending-reboot":
                    self.mutate(
                        job_id,
                        "reboot",
                        "Trigger acknowledged maintenance for the assigned profile",
                        self.restart_server,
                        server,
                    )
                    restarted = True
            await asyncio.sleep(5)

    def verify_result(self, plan):
        try:
            server = self.handle.query_dn(plan["server_dn"])
            profile = self.handle.query_dn(plan["profile_dn"])
            if (
                server.serial != plan["serial"]
                or server.assigned_to_dn != plan["profile_dn"]
                or profile.pn_dn != plan["server_dn"]
                or (profile.src_templ_name or "") != plan["template"]
                or get_firmware_version(self.handle, server.dn)
                != plan["steps"][-1]["version"]
            ):
                raise ValueError("Final server, profile, template or bundle differs")
            verify_health(self.handle, server, profile)
            observed = component_readings(self.handle, server.dn, plan["components"])
            if any(r["observed"] != r["target_version"] for r in observed):
                raise ValueError("Component versions differ")
            return ", ".join(f"{r['relative_dn']}={r['observed']}" for r in observed)
        except Exception as exc:
            raise RecoveryRequired(
                "Target firmware, hardware health or profile could not be verified"
            ) from exc

    def restore_template(self, job_id, server, plan):
        original = plan["template"]
        try:
            profile = self.assigned_profile(server)
            if profile.src_templ_name:
                raise ValueError("Profile assignment or template changed")
        except Exception as exc:
            raise RecoveryRequired(
                "Template restoration requires operator verification"
            ) from exc
        snapshot = plan["template_policy"]
        try:
            template = self.handle.query_dn(snapshot["dn"])
            if (
                template.type != snapshot["type"]
                or template.oper_host_fw_policy_name != snapshot["effective_policy"]
            ):
                raise ValueError("Template's effective policy changed")
        except Exception as exc:
            raise RecoveryRequired(
                "Template policy changed; verify the intended firmware before restoration"
            ) from exc
        self.mutate(
            job_id,
            "restore_template",
            f"Restore {original} on assigned profile",
            self.update_template,
            server,
            "",
            original,
        )
        try:
            if self.handle.query_dn(server.assigned_to_dn).src_templ_name != original:
                raise ValueError("Template mismatch")
        except Exception as exc:
            raise RecoveryRequired(
                "Original service template could not be verified"
            ) from exc
        self.journal(
            job_id,
            "template_verified",
            "Verified the original service template",
        )

    async def upgrade_firmware(self, job):
        job_id = job["instance_id"]
        try:
            try:
                plan = self.validated_plan(job)
                server = AssignedServer(
                    plan["server_dn"], plan["serial"], plan["profile_dn"]
                )
                self.assigned_profile(server)
            except ReviewRequired:
                raise
            except Exception as exc:
                raise ReviewRequired("Cannot verify inventory before dispatch") from exc
            original = plan["template"]
            self.check_stop(job_id)
            with get_db() as db:
                db.execute(
                    "UPDATE automations SET tamplate=? WHERE instance_id=?",
                    (original, job_id),
                )
            if plan["source_version"] == plan["steps"][-1]["version"]:
                try:
                    observed = self.verify_result(plan)
                except RecoveryRequired as exc:
                    raise ReviewRequired(
                        "Bundle is installed but its components or health require review"
                    ) from exc
                self.journal(
                    job_id,
                    "verified",
                    f"Already installed. Verified components: {observed}",
                )
                yield {
                    "progress": 100,
                    "message": "Target firmware and components are already installed",
                }
                return
            detached = False
            dispatched = False
            safe_to_restore = True
            try:
                if original:
                    self.check_stop(job_id)
                    self.mutate(
                        job_id,
                        "detach_template",
                        f"Detach {original} from {plan['profile_dn']}",
                        self.update_template,
                        server,
                        original,
                        "",
                    )
                    detached = True
                    if self.handle.query_dn(plan["profile_dn"]).src_templ_name:
                        raise RecoveryRequired(
                            "Template detachment could not be verified"
                        )
                    self.journal(
                        job_id, "detached", "Verified profile template detached"
                    )
                for index, step in enumerate(plan["steps"]):
                    self.check_stop(job_id)
                    version, package = step["version"], step["package"]
                    yield {"message": f"Installing {package}"}
                    self.check_stop(job_id)
                    self.mutate(
                        job_id,
                        "apply_policy",
                        f"Apply {package} to {plan['profile_dn']}",
                        self.upgrade_server,
                        server,
                        package,
                    )
                    dispatched = True
                    await self.wait_for_bundle(job_id, server, version, package)
                    self.journal(
                        job_id, "bundle_verified", f"Observed running bundle {version}"
                    )
                    yield {"progress": int(100 * (index + 1) / len(plan["steps"]))}
                    self.check_stop(job_id)
            except StopRequested:
                if dispatched:
                    safe_to_restore = False
                    raise RecoveryRequired(
                        "Stopped after policy dispatch; verify hardware and template"
                    )
                raise
            except RecoveryRequired:
                safe_to_restore = False
                raise
            except Exception as exc:
                if dispatched or detached:
                    safe_to_restore = False
                    raise RecoveryRequired(
                        "Hardware outcome must be reconciled"
                    ) from exc
                raise
            finally:
                if detached and not safe_to_restore:
                    self.journal(
                        job_id,
                        "restore_deferred",
                        "Original template recorded; inspect pending changes before restoring",
                    )
                if detached and safe_to_restore:
                    self.restore_template(job_id, server, plan)
            observed = self.verify_result(plan)
            self.journal(
                job_id,
                "verified",
                f"Verified hardware health, profile, bundle and components: {observed}",
            )
        finally:
            try:
                self.logout()
            except Exception:  # noqa: BLE001 - logout must not mask a hardware outcome
                logger.warning("UCS logout failed")
