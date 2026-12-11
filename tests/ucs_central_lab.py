"""A local, stateful subset of the UCS Central XML API used by the application."""

import re
from copy import deepcopy
from threading import Lock
from uuid import uuid4
from xml.etree import ElementTree as XML

SERIAL = "LAB-RACK-001"
SERVER = "sys/rack-unit-1"
PROFILE = "org-root/ls-lab-server"
TEMPLATE = "org-root/ls-lab-template"
MAINTENANCE = "org-root/maint-lab"
COMPONENT = "bios/fw"
PACKAGES = {"lab-middle": "4.1(1a)", "lab-target": "4.2(1a)"}
TARGET = "lab-target"
SOURCE_VERSION = "4.0(1a)"
USER = "lab-user"
PASSWORD = "loopback-only"


def lab_rule():
    return {
        "model": "LAB-MODEL",
        "domain_version": "4.2(1a)",
        "source_version": SOURCE_VERSION,
        "target_package": TARGET,
        "maintenance_policy": MAINTENANCE,
        "steps": [
            {"package": name, "version": version} for name, version in PACKAGES.items()
        ],
        "components": [{"relative_dn": COMPONENT, "target_version": PACKAGES[TARGET]}],
        "source": "Synthetic fixture for the local lab",
        "reviewed_on": "2026-01-01",
        "outage": "Simulated maintenance acknowledgement",
        "allow_profile_detach": True,
    }


def object_at(kind, dn, **attributes):
    return XML.Element(kind, dn=dn, **attributes)


class CentralLab:
    def __init__(self):
        self.lock = Lock()
        self.sessions = set()
        self.pending_package = None
        self.drop_response_after = None
        self.changes = []
        self.objects = {
            node.get("dn"): node
            for node in [
                object_at("topSystem", "sys", name="local-lab", address="127.0.0.1"),
                object_at(
                    "computeRackUnit",
                    SERVER,
                    serial=SERIAL,
                    model="LAB-MODEL",
                    assignedToDn=PROFILE,
                    operState="ok",
                    id="1",
                    name="lab-rack-1",
                    usrLbl="lab-rack-1",
                    localId="1",
                ),
                object_at(
                    "lsServer",
                    PROFILE,
                    type="instance",
                    operState="ok",
                    pnDn=SERVER,
                    srcTemplName="lab-template",
                    operSrcTemplName=TEMPLATE,
                    operMaintPolicyName=MAINTENANCE,
                    hostFwPolicyName="lab-original",
                    domain="lab-domain",
                ),
                object_at(
                    "lsServer",
                    TEMPLATE,
                    type="updating-template",
                    operHostFwPolicyName=f"org-root/fw-{TARGET}",
                ),
                object_at("lsmaintMaintPolicy", MAINTENANCE, uptimeDisr="user-ack"),
                object_at(
                    "lsmaintAck",
                    PROFILE + "/ack",
                    operState="applied",
                    adminState="untriggered",
                ),
                object_at(
                    "extpolClient",
                    "sys/policy/client-lab",
                    name="lab-domain",
                    version="4.2(1a)",
                    connectionState="connected",
                    operState="registered",
                ),
                object_at(
                    "firmwareStatus",
                    SERVER + "/fw-status",
                    packageVersion=SOURCE_VERSION,
                ),
                object_at(
                    "firmwareRunning", f"{SERVER}/{COMPONENT}", version=SOURCE_VERSION
                ),
                *(
                    object_at(
                        "firmwareComputeHostPack",
                        f"org-root/fw-{name}",
                        name=name,
                        rackBundleVersion=version,
                        bladeBundleVersion=version,
                    )
                    for name, version in PACKAGES.items()
                ),
            ]
        }

    def __call__(self, body):
        try:
            request = XML.fromstring(body)
        except XML.ParseError:
            return 400, b"Malformed XML"
        with self.lock:
            try:
                response = self.dispatch(request)
            except ValueError as error:
                response = XML.Element("error", errorCode="100", errorDescr=str(error))
            return None if response is None else (200, XML.tostring(response))

    def dispatch(self, request):
        operation = request.tag
        response = XML.Element(operation, response="yes")
        if operation == "aaaLogin":
            if (request.get("inName"), request.get("inPassword")) != (USER, PASSWORD):
                raise ValueError("Credentials rejected by local lab")
            token = uuid4().hex
            self.sessions.add(token)
            response.attrib.update(
                outCookie=token,
                outRefreshPeriod="600",
                outVersion="2.1(1a)",
                outSessionId=token,
                outPriv="admin",
            )
            return response

        token = request.get("inCookie" if operation == "aaaLogout" else "cookie")
        if token not in self.sessions:
            raise ValueError("Unknown local lab session")
        if operation == "aaaLogout":
            self.sessions.remove(token)
        elif operation == "configResolveDn":
            config = XML.SubElement(response, "outConfig")
            if (node := self.objects.get(request.get("dn"))) is not None:
                config.append(deepcopy(node))
        elif operation in {"configResolveClass", "configResolveChildren"}:
            configs = XML.SubElement(response, "outConfigs")
            parent = request.get("inDn")
            for node in self.objects.values():
                if parent and node.get("dn").rsplit("/", 1)[0] != parent:
                    continue
                if node.tag == request.get("classId") and matches_filter(node, request):
                    configs.append(deepcopy(node))
        elif operation == "configConfMos":
            if not self.commit(request, response):
                return None
        else:
            raise ValueError("Unsupported local lab operation")
        return response

    def commit(self, request, response):
        pairs = request.findall("inConfigs/pair")
        if len(pairs) != 1 or len(pairs[0]) != 1:
            raise ValueError("The lab expects one managed object per commit")
        requested = pairs[0][0]
        dn = requested.get("dn")
        if dn != pairs[0].get("key"):
            raise ValueError("Inconsistent managed object key")
        if dn == PROFILE and requested.tag == "lsServer":
            change = self.change_profile(requested)
        elif dn == PROFILE + "/ack" and requested.tag == "lsmaintAck":
            change = self.acknowledge(requested)
        else:
            raise ValueError("Unexpected managed object in local lab write")
        self.changes.append(change)
        if change == self.drop_response_after:
            self.drop_response_after = None
            return False
        configs = XML.SubElement(response, "outConfigs")
        reply_pair = XML.SubElement(configs, "pair", key=dn)
        reply_pair.append(deepcopy(self.objects[dn]))
        return True

    def change_profile(self, requested):
        profile = self.objects[PROFILE]
        template = requested.get("srcTemplName")
        if template is not None:
            if template not in ("", "lab-template") or self.pending_package:
                raise ValueError("Unexpected template change")
            profile.set("srcTemplName", template)
            return "restore" if template else "detach"
        package = requested.get("hostFwPolicyName")
        if (
            package not in PACKAGES
            or profile.get("srcTemplName")
            or self.pending_package
        ):
            raise ValueError("Unexpected firmware policy change")
        profile.set("hostFwPolicyName", package)
        if package == TARGET:
            self.pending_package = package
            profile.set("operState", "pending-reboot")
            self.objects[PROFILE + "/ack"].set("operState", "waiting-for-user")
        else:
            self.install(package)
        return package

    def acknowledge(self, requested):
        if (
            requested.get("adminState") != "trigger-immediate"
            or not self.pending_package
        ):
            raise ValueError("No simulated package awaiting acknowledgement")
        self.install(self.pending_package)
        self.pending_package = None
        self.objects[PROFILE].set("operState", "ok")
        self.objects[PROFILE + "/ack"].set("operState", "applied")
        return "reboot"

    def install(self, package):
        version = PACKAGES[package]
        self.objects[SERVER + "/fw-status"].set("packageVersion", version)
        self.objects[f"{SERVER}/{COMPONENT}"].set("version", version)


def matches_filter(node, request):
    for predicate in request.findall("inFilter/*"):
        value = node.get(predicate.get("property"), "")
        expected = predicate.get("value", "")
        if predicate.tag == "eq" and value == expected:
            continue
        if predicate.tag == "re" and re.search(expected, value):
            continue
        return False
    return True
