"""Optional read-only live checks before dispatching a campaign job."""

import re
import time

from flask import current_app

from ..db import get_db
from ..providers.common import connection, endpoint, mapping, read_json, single
from .firmware import ReviewRequired
from .jira_rest import JiraRest

CHANGE_KEY = re.compile(r"[A-Z][A-Z0-9_]{0,30}-[1-9][0-9]{0,12}")
MANAGED_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}")


def _jira_check(config, group, approved):
    if not isinstance(approved, list) or not all(
        isinstance(name, str) and name.strip() for name in approved
    ):
        raise ReviewRequired("נדרשת רשימה תקינה של מצבי אישור ב־Jira")
    key = group["jira_key"] if group is not None else None
    if not isinstance(key, str) or not CHANGE_KEY.fullmatch(key):
        raise ReviewRequired("נדרש מפתח שינוי תקין ב־Jira לקמפיין")
    if config.get("JIRA_DEPLOYMENT") not in {"cloud", "data_center"}:
        raise ReviewRequired("נדרש חיבור Jira Cloud או Data Center לאימות השינוי")
    jira = JiraRest(config)
    with jira.session:
        jira.session.trust_env = False
        issue = jira.request(
            "GET", f"{jira.platform}/issue/{key}", params={"fields": "status"}
        )
    if issue.get("key") != key:
        raise ReviewRequired("זהות השינוי ב־Jira אינה תואמת לקמפיין")
    status = issue["fields"]["status"]["name"]
    if not isinstance(status, str) or status.strip().casefold() not in {
        name.strip().casefold() for name in approved
    }:
        raise ReviewRequired("השינוי ב־Jira אינו במצב מאושר")


def _hostname(config, job):
    serial = job["serial_number"].strip().casefold()
    aliases = mapping(config.get("VMWARE_HOSTS"))
    hostname = aliases.get(serial)
    if not hostname:
        db = get_db()
        row = db.execute(
            """SELECT hostname FROM assets WHERE serial=? COLLATE NOCASE
               AND status='active'""",
            (serial,),
        ).fetchone()
        if (
            not row
            or not row["hostname"]
            or db.execute(
                """SELECT 1 FROM assets WHERE hostname=? COLLATE NOCASE
               AND serial<>? COLLATE NOCASE AND status<>'missing' LIMIT 1""",
                (row["hostname"], serial),
            ).fetchone()
        ):
            raise ReviewRequired("נדרש זיהוי חד־משמעי של מארח ESXi במלאי או במיפוי")
        hostname = row["hostname"]
    if any(
        tag != serial and name.casefold() == hostname.casefold()
        for tag, name in aliases.items()
    ):
        raise ReviewRequired("מיפוי מארח ESXi משויך לשרתים שונים")
    return hostname


def _managed_id(ref, expected_type):
    if (
        not isinstance(ref, dict)
        or ref.get("type") != expected_type
        or not isinstance(ref.get("value"), str)
        or not MANAGED_ID.fullmatch(ref["value"])
    ):
        raise ReviewRequired("לא ניתן לאמת את שיוך המארח לאשכול ב־vCenter")
    return ref["value"]


def _ready(runtime, *, maintenance):
    return (
        isinstance(runtime, dict)
        and runtime.get("connectionState") == "connected"
        and runtime.get("powerState") == "poweredOn"
        and runtime.get("inMaintenanceMode") is maintenance
        and runtime.get("inQuarantineMode", False) is False
    )


def _cluster(config, job, minimum):
    if type(minimum) is not int or not 1 <= minimum <= 95:
        raise ReviewRequired("נדרש מספר תקין של מארחים זמינים באשכול")
    hostname = _hostname(config, job)
    origin = endpoint(config.get("VMWARE_VCENTER_URL"))
    version = config.get("VMWARE_VIM_RELEASE", "8.0.3.0")
    if not re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,3}){3}", version) or not config.get(
        "VMWARE_SESSION_ID"
    ):
        raise ReviewRequired("יש להגדיר חיבור תקין ל־vCenter ול־VI JSON")
    base = f"{origin}/sdk/vim25/{version}"
    deadline = time.monotonic() + 25
    with connection(config.get("VMWARE_CA")) as session:
        session.headers["vmware-api-session-id"] = config["VMWARE_SESSION_ID"]
        host = single(
            read_json(session, origin + "/api/vcenter/host", params={"names": hostname})
        )
        host_id = host["host"]
        if host["name"] != hostname or not MANAGED_ID.fullmatch(host_id):
            raise ReviewRequired("זהות המארח ב־vCenter אינה תואמת")

        def read(path):
            if time.monotonic() > deadline:
                raise ReviewRequired("תם הזמן לאימות מצב האשכול ב־vCenter")
            return read_json(session, base + path)

        cluster = _managed_id(
            read(f"/HostSystem/{host_id}/parent"), "ClusterComputeResource"
        )
        refs = read(f"/ClusterComputeResource/{cluster}/host")
        if not isinstance(refs, list) or len(refs) > 96:
            raise ReviewRequired("לא ניתן לאמת את רשימת המארחים באשכול")
        hosts = {_managed_id(ref, "HostSystem") for ref in refs}
        if host_id not in hosts or len(hosts) != len(refs):
            raise ReviewRequired("שיוך המארח לאשכול אינו חד־משמעי")
        # Count only peers proven to be available. Other jobs in the cluster
        # are excluded by the scheduler using the returned conflict domain.
        remaining = 0
        for peer in sorted(hosts - {host_id}):
            if _ready(read(f"/HostSystem/{peer}/runtime"), maintenance=False):
                remaining += 1
            if remaining >= minimum:
                break
        if remaining < minimum:
            raise ReviewRequired("אין די מארחים מחוברים וזמינים באשכול בזמן השדרוג")
        if not _ready(read(f"/HostSystem/{host_id}/runtime"), maintenance=True):
            raise ReviewRequired("מארח היעד חייב להיות מחובר, פועל ובמצב תחזוקה")
        return "cluster:" + cluster.casefold()


def preflight(job, group):
    """Return additional scheduling exclusions, or stop on any required failed check."""
    config = current_app.config
    approved = config.get("UPGRADE_JIRA_APPROVED_STATUSES", [])
    minimum = config.get("UPGRADE_VMWARE_MIN_REMAINING", 0)
    service = "Jira"
    try:
        if approved != []:
            _jira_check(config, group, approved)
        service = "vCenter"
        if type(minimum) is int and minimum == 0:
            return frozenset()
        return frozenset({_cluster(config, job, minimum)})
    except ReviewRequired:
        raise
    except Exception as error:
        # All adapter, transport and malformed response failures stop dispatch.
        raise ReviewRequired(f"לא ניתן לאמת את תנאי השדרוג מול {service}") from error
