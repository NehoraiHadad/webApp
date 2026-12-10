from omegaApp.logger_manager import LoggerManager
from omegaApp.db import get_db
from contextlib import contextmanager
import re
import time
import asyncio

from flask import current_app

from ucscsdk.ucschandle import UcscHandle
from ucscsdk.ucscexception import UcscException


logger = LoggerManager().get_logger()


@contextmanager
def inventory_handle():
    handle = UcscHandle(
        current_app.config["IP_CENTRAL"],
        current_app.config["USER_NAME_CENTRAL"],
        current_app.config["PASSWORD_CENTRAL"],
    )
    handle.login()
    try:
        yield handle
    finally:
        handle.logout()


def server_matches(handle, criteria, query):
    if not isinstance(query, str) or not re.fullmatch(r"[\w. /:-]{1,160}", query):
        raise ValueError("Invalid server identifier")
    if criteria == "name":
        filter_str = rf'(usr_lbl, ".*\b{re.escape(query)}\b$", type="re")'
    else:
        field = {"serial_number": "serial", "location": "name"}[criteria]
        filter_str = f'({field},"{query}", type="eq")'
    for kind in ("ComputeRackUnit", "ComputeBlade"):
        for server in handle.query_classid(kind, filter_str=filter_str) or ():
            if (
                criteria == "name"
                or getattr(server, field, "").casefold() == query.casefold()
            ):
                yield kind, server


def lookup_server(criteria, query):
    with inventory_handle() as handle:
        match = next(server_matches(handle, criteria, query), None)
        if not match:
            return {"status": "not_found", "response": "לא נמצא שרת"}
        kind, server = match
        data = {
            key: getattr(server, key)
            for key in ("serial", "dn", "name", "usr_lbl", "local_id")
        }
        data.update(
            ls_dn=server.assigned_to_dn,
            id=server.server_id if kind == "ComputeBlade" else server.id,
            version=get_firmware_version(handle, server.dn),
            domain=get_domain_name(handle, server.assigned_to_dn, server.dn),
        )
        return {
            "status": "success",
            "data": data,
            "response": f"מצאתי את השרת {server.name}",
        }


def get_firmware_version(handle, server_dn):
    # Retrieve associated firmware running details
    rows = handle.query_children(in_dn=server_dn, class_id="FirmwareStatus") or []
    fw_details = rows[0] if rows else None

    if fw_details:
        return fw_details.package_version

    print("No firmware version found for the server.")
    return None


def get_domain_name(handle, server_ls_dn, blade_dn):
    # Query the server managed object
    if server_ls_dn:
        server = handle.query_dn(server_ls_dn)
        if not server:
            print(f"No server found with Ls_DN: {server_ls_dn}")
            return None

        if server.domain:
            return server.domain
    else:
        domain_list = handle.query_classid(class_id="ExtpolClient")
        for domain in domain_list:
            if domain.id in blade_dn:
                return domain.name

    print("No domain found for the server.")
    return None


def get_firmware_list():
    with inventory_handle() as handle:
        return [
            {
                key: getattr(package, key)
                for key in ("dn", "name", "blade_bundle_version", "rack_bundle_version")
            }
            for package in handle.query_classid(class_id="FirmwareComputeHostPack")
        ]


class StopRequested(Exception):
    """No further hardware changes should be submitted."""


class RecoveryRequired(Exception):
    """An operator must reconcile hardware state before another job can run."""


class UCSFirmwareUpgrader:
    def __init__(self, hostname, username, password):
        self.handle = UcscHandle(hostname, username, password)
        self.upgrade_status = {}  # Dictionary to store upgrade status for each server
        self.login()

    def login(self):
        try:
            self.handle.login()
            logger.info("Successfully logged in to UCSC")
        except UcscException as e:
            logger.error(f"Failed to log in to UCSC: {str(e)}")
            raise

    def logout(self):
        if self.handle:
            self.handle.logout()
            logger.info("Logged out from UCSC")

    def find_upgrade_server(self, serial_number):
        matches = list(server_matches(self.handle, "serial_number", serial_number))
        if len(matches) > 1:
            raise ValueError("Multiple servers match the requested serial number")
        return matches[0][1] if matches else None

    def check_server_profile(self, server):
        try:
            ls_server = self.handle.query_dn(server.assigned_to_dn)
            if ls_server:
                logger.info(f"Server {server.dn} has a service profile")
                return True
            else:
                logger.info(f"Server {server.dn} does not have a service profile")
                return False
        except UcscException as e:
            logger.error(f"Error checking server profile: {str(e)}")
            raise Exception(f"Error checking server profile: {str(e)}")

    def disconnect_template(self, server):
        try:
            ls_server = self.handle.query_dn(server.assigned_to_dn)
            if ls_server:
                original_template = ls_server.src_templ_name
                ls_server.src_templ_name = ""
                self.handle.set_mo(ls_server)
                self.handle.commit()
                logger.info(f"Disconnected template from server: {server.dn}")
                return original_template
            else:
                logger.warning(f"No profile found for server {server.dn}")
        except UcscException as e:
            logger.error(f"Error disconnectiong template: {str(e)}")
            raise

    def connect_template(self, server, original_template):
        try:
            ls_server = self.handle.query_dn(server.assigned_to_dn)
            if ls_server:
                ls_server.src_templ_name = original_template
                self.handle.set_mo(ls_server)
                self.handle.commit()
                logger.info(f"Reconnected profile to server {server.dn}")
            else:
                logger.warning(f"No profile found for server {server.dn}")
        except UcscException as e:
            logger.error(f"Error connecting profile: {str(e)}")
            raise

    def upgrade_server(self, server, firmware_version):
        profile = self.handle.query_dn(server.assigned_to_dn)
        if profile is None:
            raise ValueError("Assigned service profile no longer exists")
        profile.host_fw_policy_name = firmware_version
        self.handle.add_mo(profile, modify_present=True)
        self.handle.commit()

    def restart_server(self, server):
        # LsmaintAck is the "ack" child of this specific LsServer in the UCS SDK.
        ack = self.handle.query_dn(f"{server.assigned_to_dn}/ack")
        if ack is None:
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
        if row is None or row["status"] == "stopping":
            raise StopRequested()

    async def upgrade_firmware(self, job):
        original = None
        job_id = job["instance_id"]
        try:
            server = self.find_upgrade_server(job["serial_number"])
            if not server or not self.check_server_profile(server):
                raise ValueError("Server or assigned service profile not found")
            profile = self.handle.query_dn(server.assigned_to_dn)
            original = profile.src_templ_name or ""
            running = get_firmware_version(self.handle, server.dn)
            steps = [job["data"]]
            if self.needs_double_upgrade(running, job["force_direct_upgrade"]):
                intermediate = job["intermediate_version"]
                if not intermediate or intermediate == job["data"]:
                    raise ValueError(
                        "A distinct intermediate firmware package is required"
                    )
                steps.insert(0, intermediate)
            packages = {}
            for package in self.handle.query_classid("FirmwareComputeHostPack"):
                if package.name in steps:
                    if package.name in packages:
                        raise ValueError("Firmware package name is ambiguous")
                    packages[package.name] = package
            version_field = (
                "blade_bundle_version"
                if server.__class__.__name__ == "ComputeBlade"
                else "rack_bundle_version"
            )
            expected = [
                getattr(packages.get(step), version_field, None) for step in steps
            ]
            if not all(expected):
                raise ValueError(
                    "Missing target firmware bundle for this hardware type"
                )
            if len(set(expected)) != len(expected):
                raise ValueError("Intermediate and target firmware bundles must differ")
            self.check_stop(job_id)
            with get_db() as db:
                db.execute(
                    "UPDATE automations SET tamplate=? WHERE instance_id=?",
                    (original, job_id),
                )
            dispatched = False
            try:
                if original:
                    self.disconnect_template(server)
                for index, (step, version) in enumerate(zip(steps, expected)):
                    self.check_stop(job_id)
                    if get_firmware_version(self.handle, server.dn) == version:
                        continue
                    yield {"message": f"Installing {step}"}
                    dispatched = True
                    self.upgrade_server(server, step)
                    deadline = time.monotonic() + current_app.config.get(
                        "FIRMWARE_TIMEOUT", 3600
                    )
                    restarted = False
                    while get_firmware_version(self.handle, server.dn) != version:
                        self.check_stop(job_id)
                        if time.monotonic() >= deadline:
                            raise RecoveryRequired(
                                "Timed out waiting for the target firmware"
                            )
                        state = self.handle.query_dn(server.assigned_to_dn).oper_state
                        if "fail" in str(state).lower():
                            raise RecoveryRequired(
                                "Hardware reported a firmware failure"
                            )
                        if state == "pending-reboot" and not restarted:
                            self.check_stop(job_id)
                            self.restart_server(server)
                            restarted = True
                        await asyncio.sleep(5)
                    yield {"progress": int(100 * (index + 1) / len(steps))}
                    self.check_stop(job_id)
            except StopRequested:
                if (
                    dispatched
                    and get_firmware_version(self.handle, server.dn) != version
                ):
                    raise RecoveryRequired(
                        "Stop requested after dispatch; verify firmware state"
                    )
                raise
            except Exception as exc:
                if dispatched:
                    raise RecoveryRequired(
                        "Verify the firmware state before retrying"
                    ) from exc
                raise
            finally:
                if original:
                    try:
                        self.connect_template(server, original)
                        if (
                            self.handle.query_dn(server.assigned_to_dn).src_templ_name
                            != original
                        ):
                            raise ValueError("Template mismatch")
                    except Exception as exc:
                        raise RecoveryRequired(
                            "Original service template could not be verified"
                        ) from exc
            if get_firmware_version(self.handle, server.dn) != expected[-1]:
                raise RecoveryRequired("Target firmware could not be verified")
        finally:
            try:
                self.logout()
            except Exception:
                logger.warning("UCS logout failed")

    @staticmethod
    def needs_double_upgrade(current_version, force_direct_upgrade=False):
        import re

        match = re.match(r"^(\d+)\.(\d+)", current_version or "")
        if not match:
            raise ValueError("Unknown firmware version; compatibility requires review")
        return int(match[1]) < 4 and not force_direct_upgrade
