"""Read-only evidence providers for work orders. Operators select named checks only."""

import hashlib
import json
import re
import time
from urllib.parse import urlsplit

import requests
from flask import current_app

from .model import WorkError
from .store import active, encode

BUILTINS = {
    "manual": "אישור ידני עם תיעוד",
    "inventory": "נכס פעיל ומקושר ל־DCIM במלאי",
}
MAX_BYTES = 8192


def validate_checks(config):
    profiles = config["WORK_CHECKS"]
    if not isinstance(profiles, dict):
        raise TypeError("Invalid WORK_CHECKS")
    for name, rule in profiles.items():
        if (
            not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", name)
            or name in BUILTINS
            or not isinstance(rule, dict)
            or set(rule) - {"label", "max_age", "repeat_after"}
            or not isinstance(rule.get("label"), str)
            or not rule["label"].strip()
            or len(rule["label"]) > 80
            or not rule["label"].isprintable()
        ):
            raise ValueError("Invalid WORK_CHECKS profile")
        for field, default, minimum in (("max_age", 300, 1), ("repeat_after", 0, 0)):
            value = rule.get(field, default)
            if type(value) is not int or not minimum <= value <= 86400:
                raise ValueError("Invalid WORK_CHECKS interval")
    if profiles:
        url = urlsplit(config["WORK_MONITOR_URL"] or "")
        if (
            url.scheme != "https"
            or url.port == 0
            or not url.hostname
            or url.username is not None
            or url.fragment
            or url.query
            or not config["WORK_MONITOR_TOKEN"]
            or not config["WORK_MONITOR_CA"]
        ):
            raise ValueError(
                "WORK_CHECKS requires a fixed HTTPS WORK_MONITOR_URL and WORK_MONITOR_TOKEN"
            )


def choices():
    return {
        **BUILTINS,
        **{key: r["label"] for key, r in current_app.config["WORK_CHECKS"].items()},
    }


def definition(kind):
    if kind in BUILTINS:
        return kind
    config = current_app.config
    rule = config["WORK_CHECKS"].get(kind)
    if not rule:
        raise WorkError("פרופיל האימות אינו זמין")
    return hashlib.sha256(
        encode([kind, config["WORK_MONITOR_URL"], rule]).encode()
    ).hexdigest()


def observation(check, row):
    """Retrieve an attestation, never initiate a probe from user-supplied input."""
    config = current_app.config
    identity = {
        "check": check["kind"],
        "jira_id": row["jira_id"],
        "dcim_id": row["dcim_id"],
        "serial": row["serial"],
        "request_id": check["request_id"],
    }
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.get(
                config["WORK_MONITOR_URL"],
                params=identity,
                headers={
                    "Authorization": "Bearer " + config["WORK_MONITOR_TOKEN"],
                    "Accept": "application/json",
                },
                verify=config["WORK_MONITOR_CA"],
                timeout=(3, 5),
                stream=True,
                allow_redirects=False,
            ) as response:
                if (
                    response.status_code != 200
                    or response.headers.get("Content-Type", "")
                    .split(";")[0]
                    .strip()
                    .lower()
                    != "application/json"
                ):
                    raise ValueError
                body = bytearray()
                for chunk in response.iter_content(2048):
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:
                        raise ValueError
                data = json.loads(body)
        if not isinstance(data, dict) or any(
            data.get(k) != v for k, v in identity.items()
        ):
            raise ValueError
        stamp = data["observed_at"]
        ref = data["evidence_id"]
        if (
            type(data["passed"]) is not bool
            or type(stamp) is not int
            or not isinstance(ref, str)
            or not re.fullmatch(r"[a-zA-Z0-9._:-]{1,100}", ref)
        ):
            raise ValueError
    except (ValueError, KeyError, requests.RequestException, RecursionError) as exc:
        raise WorkError("לא התקבלה תוצאת ניטור תקינה עבור המשימה") from exc
    now = int(time.time())
    rule = config["WORK_CHECKS"][check["kind"]]
    if not max(check["requested_at"], now - rule.get("max_age", 300)) <= stamp <= now:
        raise WorkError("זמן המדידה מחוץ לחלון האימות")
    return data["passed"], ref, stamp


def evaluate(db, check, row):
    if check["kind"] == "inventory":
        found = db.execute(
            "SELECT dcim_id FROM assets WHERE serial=?", (row["serial"],)
        ).fetchone()
        ok = bool(found and found[0] and active(db, row["serial"]))
        return ok, "מלאי מקומי", int(time.time())
    return observation(check, row)
