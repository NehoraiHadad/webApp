"""Shared read limits, configuration validation and public result contract."""

import json
import time
from contextlib import contextmanager

import requests

from ..modules.redfish import RedfishError, https_url


class ObservationError(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__(status)


def inspect_provider(provider, asset, config):
    data = {}
    try:
        if not any(config.get(key) for key in provider.REQUIRED):
            raise ObservationError("unconfigured")
        if asset["status"] == "conflict":
            raise ObservationError("ambiguous")
        if asset["status"] != "active" or not asset["serial"]:
            raise ObservationError("missing_identity")
        if not all(config.get(key) for key in provider.REQUIRED):
            raise ObservationError("configuration_error")
        if any(
            not isinstance(config[key], str) or not config[key].strip()
            for key in provider.REQUIRED
            if key != "REDFISH_TARGETS"
        ):
            raise ObservationError("configuration_error")
        data = provider.inspect(asset, config)
        status = "ok"
    except ObservationError as exc:
        status = exc.status
    except RedfishError as exc:
        status = "unauthorized" if exc.code in ("auth", "forbidden") else "unavailable"
    except (requests.RequestException, OSError, ValueError, TypeError, RecursionError):
        status = "unavailable"
    return {"provider": provider.NAME, "status": status, "data": data}


@contextmanager
def connection(ca):
    if ca is None or ca == "":
        ca = True
    if ca is not True and (not isinstance(ca, str) or not ca.strip()):
        raise ObservationError("configuration_error")
    with requests.Session() as session:
        session.trust_env = False
        session.verify = ca
        yield session


def endpoint(value, *, allow_path=False):
    try:
        parsed = https_url(value)
    except ValueError as exc:
        raise ObservationError("configuration_error") from exc
    if parsed.query or (not allow_path and parsed.path not in ("", "/")):
        raise ObservationError("configuration_error")
    return value.rstrip("/")


def mapping(value):
    if value is None:
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError) as exc:
            raise ObservationError("configuration_error") from exc
    if not isinstance(value, dict):
        raise ObservationError("configuration_error")
    normalized = {}
    for tag, target in value.items():
        if (
            not isinstance(tag, str)
            or not tag.strip()
            or not isinstance(target, str)
            or not target.strip()
            or tag.strip().casefold() in normalized
        ):
            raise ObservationError("configuration_error")
        normalized[tag.strip().casefold()] = target.strip()
    return normalized


def single(rows):
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ObservationError("unavailable")
    if len(rows) != 1:
        raise ObservationError("ambiguous" if rows else "not_found")
    return rows[0]


def read_json(session, url, *, params=None, rpc=None):
    """POST is used exclusively for read-only Zabbix JSON-RPC methods."""
    deadline = time.monotonic() + 8
    with session.request(
        "GET" if rpc is None else "POST",
        url,
        params=params,
        json=rpc,
        timeout=(3, 5),
        allow_redirects=False,
        stream=True,
    ) as response:
        if response.status_code in (401, 403):
            raise ObservationError("unauthorized")
        if response.status_code != 200:
            raise ObservationError("unavailable")
        body = bytearray()
        for chunk in response.iter_content(8192):
            body.extend(chunk)
            if len(body) > 1024 * 1024 or time.monotonic() > deadline:
                raise ObservationError("unavailable")
        return json.loads(body)


def device_record(page, *, records, count, next_page, field, serial):
    """A unique serial match must be complete, even with server-side page limits."""
    if not isinstance(page, dict) or type(page.get(count)) is not int:
        raise ObservationError("unavailable")
    if page[count] > 1 or page.get(next_page):
        raise ObservationError("ambiguous")
    rows = page.get(records)
    if not isinstance(rows, list) or page[count] != len(rows):
        raise ObservationError("unavailable")
    result = single(rows)
    tag = result.get(field)
    if not isinstance(tag, str) or tag.strip().casefold() != serial.casefold():
        raise ObservationError("identity_mismatch")
    return result


def display_fields(fields):
    """Only pass simple, bounded display values to the application."""
    output = {}
    for key, value in fields.items():
        if isinstance(value, str) and value.strip():
            output[key] = value.strip()[:256]
        elif type(value) is int:
            output[key] = value
    return output
