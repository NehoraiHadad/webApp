"""Reconcile one verified firmware revision with its IT Advisor server record."""

import json
import re
from pathlib import Path

import requests
from flask import current_app

from ..auth import transport
from ..security import require_integration_write
from .dcim_client import AmbiguousAsset, DCIMClient


class FirmwareConflict(ValueError):
    """The operator must verify the mapping, asset identity or existing revision."""


def _property_name(requested):
    default = current_app.config.get("DCIM_FIRMWARE_PROPERTY")
    components = current_app.config.get("DCIM_DELL_FIRMWARE_PROPERTIES")
    name = default if requested is None else requested
    if (
        not isinstance(name, str)
        or not name.strip()
        or name.strip() != name
        or not name.isprintable()
        or (
            name != default
            and (not isinstance(components, dict) or name not in components.values())
        )
    ):
        raise FirmwareConflict("Invalid or unconfigured firmware property")
    return name


def _patch_media_type():
    """Use the existing panel API contract unless the site exports a specification."""
    filename = current_app.config.get("DCIM_OPENAPI_FILE")
    if not filename:
        return "application/json"
    try:
        spec = json.loads(Path(filename).read_text(encoding="utf-8-sig"))
        routes = [
            entry
            for path, entry in spec["paths"].items()
            if re.search(r"/assets/\{[^/{}]+\}/?$", path)
            and "get" in entry
            and "patch" in entry
        ]
        if len(routes) != 1:
            raise FirmwareConflict(
                "Expected GET and PATCH on one IT Advisor asset route"
            )
        patch = routes[0]["patch"]
        media = patch.get("requestBody", {}).get("content") or patch.get(
            "consumes", spec.get("consumes", [])
        )
    except (OSError, json.JSONDecodeError, KeyError, AttributeError, TypeError) as exc:
        raise FirmwareConflict("Invalid IT Advisor asset specification") from exc
    for kind in ("application/json-patch+json", "application/json"):
        if isinstance(media, (list, dict)) and kind in media:
            return kind
    raise FirmwareConflict("Expected an explicit JSON patch media type in IT Advisor")


def _resolve_asset(serial, asset_id):
    try:
        row = DCIMClient().search_asset(
            {"type": "server", "q": serial}, include_details=False
        )
    except AmbiguousAsset as exc:
        raise FirmwareConflict("Multiple IT Advisor assets match this serial") from exc
    if (
        not row
        or row["id"] in (".", "..")
        or (asset_id is not None and row["id"] != asset_id)
        or row.get("type", "server") != "server"
    ):
        raise FirmwareConflict("No matching IT Advisor server")
    return row["id"]


def _read_revision(asset_id, serial, name):
    response = transport().asset(asset_id)
    asset = response.json()
    if (
        not isinstance(asset, dict)
        or asset.get("id") != asset_id
        or asset.get("type") != "server"
    ):
        raise FirmwareConflict("IT Advisor server identity changed")
    serials = [
        asset[k] for k in ("serialNumber", "serial", "serial_number") if k in asset
    ]
    if not serials or any(
        not isinstance(value, str) or value.strip().casefold() != serial.casefold()
        for value in serials
    ):
        raise FirmwareConflict("IT Advisor hardware serial does not match")
    properties = asset.get("customProperties")
    if not isinstance(properties, dict):
        raise FirmwareConflict("IT Advisor custom properties are unavailable")
    current = properties.get(name)
    if isinstance(current, dict) and "value" in current:
        current = current["value"]
    if current is not None and not isinstance(current, str):
        raise FirmwareConflict("Expected a text firmware property")
    return current, response.headers.get("ETag")


def _write_revision(asset_id, name, version, etag):
    headers = {"Content-Type": _patch_media_type()}
    if etag:
        headers["If-Match"] = etag
    # ITA uses singular customProperty for writes, plural customProperties for reads.
    pointer = "/customProperty/" + name.replace("~", "~0").replace("/", "~1")
    try:
        transport().asset(
            asset_id,
            "PATCH",
            headers=headers,
            json=[{"op": "add", "path": pointer, "value": version}],
        )
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code in (409, 412):
            raise FirmwareConflict("IT Advisor rejected the firmware change") from exc
        raise


def sync_firmware(
    serial,
    version,
    *,
    expected_version=None,
    asset_id=None,
    property_name=None,
    bind_asset=None,
):
    """Pin identity before the first write. Only acknowledge a verified revision."""
    require_integration_write("dcim")
    name = _property_name(property_name)
    if not isinstance(serial, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_.-]{0,159}", serial
    ):
        raise FirmwareConflict("Invalid hardware serial")
    if not isinstance(version, str) or not version.strip() or not version.isprintable():
        raise FirmwareConflict("Invalid firmware revision")

    resolved = _resolve_asset(serial, asset_id)
    current, etag = _read_revision(resolved, serial, name)
    if asset_id is None and bind_asset is not None:
        bind_asset(resolved)
    if current == version:
        return resolved
    if current not in (None, "", expected_version):
        raise FirmwareConflict(
            "IT Advisor revision differs from the pre-upgrade revision"
        )

    _write_revision(resolved, name, version, etag)
    observed, _ = _read_revision(resolved, serial, name)
    if observed != version:
        raise ValueError("IT Advisor has not confirmed the new firmware revision")
    return resolved
