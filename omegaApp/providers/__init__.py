"""On-demand, read-only observations for a single registered physical asset."""

import os
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, current_app, jsonify
from werkzeug.exceptions import NotFound

from ..asset_registry import lookup
from ..db import get_db
from . import netbox, ome, redfish, vmware, zabbix
from .common import inspect_provider

bp = Blueprint("providers", __name__, url_prefix="/api/providers")
PROVIDERS = (zabbix, vmware, redfish, netbox, ome)


def register(app):
    for provider in PROVIDERS:
        for key in provider.SETTINGS:
            if key not in app.config and not app.testing:
                app.config[key] = os.getenv(key)
    app.register_blueprint(bp)


@bp.get("/<asset_id>")
def inspect_asset(asset_id):
    db = get_db()
    asset = lookup(db, asset_id)
    if asset is None:
        raise NotFound("הנכס לא נמצא")
    # Materialize only the authenticated inventory identity and relevant settings.
    # No Flask request or database state crosses the thread boundary.
    identity = {key: asset.get(key) for key in ("serial", "hostname", "status")}
    if (
        identity["hostname"]
        and db.execute(
            """SELECT 1 FROM assets WHERE hostname=? COLLATE NOCASE
           AND asset_id<>? AND status<>'missing' LIMIT 1""",
            (identity["hostname"], asset["asset_id"]),
        ).fetchone()
    ):
        # Fall back to serial-based lookups if the local hostname is ambiguous.
        identity["hostname"] = None
    with ThreadPoolExecutor(max_workers=len(PROVIDERS)) as executor:
        observations = []
        for provider in PROVIDERS:
            config = {key: current_app.config.get(key) for key in provider.SETTINGS}
            observations.append(
                executor.submit(inspect_provider, provider, identity, config)
            )
        return jsonify(providers=[item.result() for item in observations])
