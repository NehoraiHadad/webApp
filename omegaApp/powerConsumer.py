from collections import Counter
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)

from .modules.inventory_fields import number
from .modules.server_dashboard import get_server_manager
from .modules.server_manager import server_manager

bp = Blueprint("powerConsumer", __name__, url_prefix="/powerConsumer")

MOCK_ASSETS = {
    "server1": {
        "basic_data": {
            "id": "server1",
            "type": "server",
            "rackName": "Rack-101",
            "parentName": "DataCenter-1",
        },
        "data": {
            "serialNumber": "SN123456",
            "modelName": "PowerEdge R740",
            "name": "Web Server 1",
            "powerConsumer": {"estimatedLoad": 450, "nameplate": 750},
        },
        "power_consumer": {"estimatedLoad": 450, "max": 750},
    },
    "server2": {
        "basic_data": {
            "id": "server2",
            "type": "server",
            "rackName": "Rack-102",
            "parentName": "DataCenter-1",
        },
        "data": {
            "serialNumber": "SN789012",
            "modelName": "ProLiant DL380",
            "name": "Database Server",
            "powerConsumer": {"estimatedLoad": 600, "nameplate": 1000},
        },
        "power_consumer": {"estimatedLoad": 600, "max": 1000},
    },
    "server3": {
        "basic_data": {
            "id": "server3",
            "type": "server",
            "rackName": "Rack-103",
            "parentName": "DataCenter-2",
        },
        "data": {
            "serialNumber": None,
            "modelName": "ThinkSystem SR650",
            "name": "Application Server",
            "powerConsumer": {"estimatedLoad": 350, "nameplate": 500},
        },
        "power_consumer": {"estimatedLoad": 350, "max": 500},
    },
}


@bp.route("/search", methods=("POST",))
def search():
    query = request.form.get("query", "").strip()
    asset_type = request.form.get("selectType", request.form.get("type", "server"))
    if asset_type not in {"server", "rack"} or not query:
        flash("נא להזין ערך לחיפוש")
        return redirect(url_for("index"))
    error, assets = fetch_assets(query, asset_type)
    if error:
        flash(error)
        return redirect(url_for("index"))
    assets = assets or {}
    estimates = {}
    serials = {}
    for key, asset in assets.items():
        power = asset.get("power_consumer") or {}
        estimates[key] = estimate_costs(power.get("estimatedLoad"))
        serial = asset["data"].get("serialNumber")
        if asset_type == "server" and isinstance(serial, str) and serial.strip():
            serials[key] = serial.strip().casefold()
    counts = Counter(serials.values())
    readings = get_server_manager().power_by_serial() if serials else {}
    measurements = {
        key: readings[serial]
        for key, serial in serials.items()
        if counts[serial] == 1 and readings.get(serial)
    }
    available = [Decimal(str(e["powerValue"])) for e in estimates.values() if e]
    return render_template(
        "powerConsumer/powerConsumer.html",
        assets=assets,
        estimates=estimates,
        measurements=measurements,
        estimated_count=len(available),
        total=estimate_costs(sum(available)) if available else None,
        query=query,
        asset_type=asset_type,
    )


def estimate_costs(watts):
    watts = number(watts)
    if watts is None or watts < 0:
        return None
    price = Decimal(str(current_app.config.get("POWER_PRICE_PER_KWH", 0.4)))
    factor = Decimal(str(current_app.config.get("POWER_OVERHEAD_FACTOR", 1.7)))
    kilowatts = Decimal(str(watts)) / 1000
    periods = (("שעה", 1), ("יום", 24), ("30 ימים", 720), ("365 ימים", 8760))

    def amounts(multiplier):
        return [
            float(
                (kilowatts * hours * multiplier).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
            )
            for _, hours in periods
        ]

    try:
        return {
            "labels": [label for label, _ in periods],
            "basicCosts": amounts(price),
            "totalCosts": amounts(price * factor),
            "energyKwh": amounts(1),
            "powerValue": watts,
            "tariff": float(price),
            "overhead": float(factor),
        }
    except InvalidOperation:
        return None


def fetch_assets(query: str, assets_type: str | None = None):
    try:
        error, assets = server_manager.search_servers(query, assets_type or "server")
        if assets or not current_app.config.get("USE_FIXTURES"):
            return error, assets
        # Retain the original power search fixture identifiers.
        filtered_assets = {
            k: v
            for k, v in MOCK_ASSETS.items()
            if v["basic_data"]["type"] == assets_type
            and (
                query.lower() in v["data"]["name"].lower()
                or query.lower() in (v["data"]["serialNumber"] or "").lower()
            )
        }
        return None, filtered_assets
    except (ValueError, TypeError):
        current_app.logger.exception("Invalid DCIM power data")
        return "אירעה שגיאה בעת אחזור הנתונים", None
