from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    url_for,
    current_app,
)

import requests
from .modules.dcim_client import DCIMClient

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
    query = request.form["query"]
    assets_type = request.form["selectType"]
    error, assets = fetch_assets(query, assets_type)

    if error is not None:
        flash(error)
        return redirect(url_for("index"))

    if not assets:
        assets = {}

    return render_template("powerConsumer/powerConsumer.html", assets=assets)


def fetch_assets(query: str, assets_type: str = None):
    try:
        # For development/testing, return mock data
        if current_app.config.get("USE_FIXTURES"):
            # Filter mock assets based on query (case-insensitive)
            filtered_assets = {
                k: v
                for k, v in MOCK_ASSETS.items()
                if query.lower() in v["data"]["name"].lower()
                or query.lower() in (v["data"]["serialNumber"] or "").lower()
            }
            return None, filtered_assets if filtered_assets else None

        # Original production code
        error, assets = search_assets(query, assets_type)
        if error is None and assets:
            assets_data_dict = get_all_asset_info_by_ids(assets)
            if assets_type == "server":
                assets_data_dict = get_power_consumer_items(assets_data_dict)
            return error, assets_data_dict
        return error, None
    except Exception as e:
        print(f"Error in fetch_assets: {str(e)}")
        return "אירעה שגיאה בעת אחזור הנתונים", None


def search_assets(query: str, assets_type: str = None, returnItemsLimit: int = 100):
    try:
        rows = DCIMClient().get_all_assets(
            limit=returnItemsLimit, type=assets_type, query=query
        )
    except (ValueError, requests.RequestException):
        return "שירות DCIM אינו זמין", []
    excluded = {
        "generic-equipment",
        "rack-mount-pdu",
        "rack",
        "patch-panel",
        "server-room",
    }
    assets = [
        row
        for row in rows
        if row.get("type") == assets_type or row.get("type") not in excluded
    ]
    return (None if assets else "לא מצאתי מה שחיפשת..."), assets


def get_all_asset_info_by_ids(assets: list):
    client = DCIMClient()
    return {
        asset["id"]: {
            "basic_data": asset,
            "data": client.get_asset_details(asset["id"]),
        }
        for asset in assets
    }


def get_power_consumer_items(assets_data_dict: dict):

    for id in assets_data_dict:
        power_consumer = get_power_consumer(assets_data_dict[id])
        assets_data_dict[id]["power_consumer"] = power_consumer

    return assets_data_dict


def get_power_consumer(data: dict):
    try:
        power_consumer = {}
        power_consumer_data = data.get("data", {}).get("powerConsumer", {})
        power_consumer["estimatedLoad"] = power_consumer_data.get("estimatedLoad")
        power_consumer["max"] = power_consumer_data.get("nameplate")
        return power_consumer
    except Exception as e:
        print(f"Error in get_power_consumer: {str(e)}")
        return {"estimatedLoad": None, "max": None}
