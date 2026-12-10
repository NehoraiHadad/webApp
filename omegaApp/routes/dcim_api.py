"""Authenticated JSON endpoints for the IT Advisor adapter."""

import requests
from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest

from ..modules.dcim_manager import DCIMManager
from ..modules.dcim_client import AmbiguousAsset
from ..security import require_integration_write

dcim_api = Blueprint("dcim_api", __name__, url_prefix="/api/dcim")
dcim_manager = DCIMManager()


def boolean_option(value):
    if type(value) is bool:
        return value
    if isinstance(value, str) and value.lower() in ("true", "false", "1", "0"):
        return value.lower() in ("true", "1")
    raise BadRequest("Invalid boolean option")


def object_body():
    value = request.get_json()
    if not isinstance(value, dict):
        raise BadRequest("Expected an object")
    return value


def text_field(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 1024:
        raise BadRequest(f"Invalid {label}")
    return value.strip()


def _ensure_dcim_auth():
    if not dcim_manager.refresh_auth():
        return {
            "status": "error",
            "error": "IT Advisor authentication unavailable",
            "response": "נדרשת הזדהות מול מערכת ה-DCIM",
        }


@dcim_api.errorhandler(requests.HTTPError)
def upstream_http(error):
    code = error.response.status_code if error.response is not None else None
    if code == 404:
        return jsonify(status="not_found", message="Asset not found"), 404
    return jsonify(
        status="error", error="IT Advisor rejected the request"
    ), code if code in (400, 409, 412, 422, 429) else 502


@dcim_api.errorhandler(AmbiguousAsset)
def ambiguous_asset(error):
    return jsonify(
        status="ambiguous",
        candidates=error.candidates,
        response="נמצאו מספר התאמות. יש לבחור נכס לפי מזהה.",
    ), 409


@dcim_api.errorhandler(ValueError)
@dcim_api.errorhandler(requests.RequestException)
def upstream_failure(error):
    return jsonify(
        status="error", error="IT Advisor connection or response failed"
    ), 502


def search_assets(query, search_type=None, include_details=True):
    query = text_field(query, "search query")
    kind = (
        text_field(search_type, "asset type") if search_type is not None else "server"
    )
    if error := _ensure_dcim_auth():
        return error
    result = dcim_manager.client.search_asset(
        {"q": query, "type": kind}, include_details
    )
    if result:
        return {
            "status": "success",
            "data": result,
            "response": f"נמצא נכס {result.get('name', '')}",
        }
    return {
        "status": "not_found",
        "message": "לא נמצאו נכסים מתאימים",
        "response": "לא נמצאו נכסים מתאימים",
    }


def search_servers(query):
    return search_assets(query, "server")


@dcim_api.post("/assets/search")
def search_assets_api():
    data = object_body()
    result = search_assets(
        data.get("query"),
        data.get("type"),
        boolean_option(data.get("include_details", True)),
    )
    return jsonify(result), {"success": 200, "not_found": 404}.get(
        result["status"], 503
    )


@dcim_api.post("/servers/search")
def search_servers_api():
    result = search_servers(object_body().get("query"))
    return jsonify(result), {"success": 200, "not_found": 404}.get(
        result["status"], 503
    )


@dcim_api.get("/assets")
def get_all_assets():
    raw = request.args.get("limit", "1000")
    if (
        not raw.isascii()
        or not raw.isdecimal()
        or len(raw) > 4
        or not 1 <= int(raw) <= 1000
    ):
        raise BadRequest("Invalid limit")
    details = boolean_option(request.args.get("include_details", "false"))
    if error := _ensure_dcim_auth():
        return error, 503
    rows = dcim_manager.client.get_all_assets(
        limit=int(raw), type=request.args.get("type"), include_details=details
    )
    if not rows:
        return jsonify(status="not_found", message="No assets found"), 404
    return jsonify(status="success", data=rows)


@dcim_api.get("/assets/<asset_id>")
def get_asset_details(asset_id):
    if error := _ensure_dcim_auth():
        return error, 503
    return jsonify(
        status="success", data=dcim_manager.client.get_asset_details(asset_id)
    )


@dcim_api.patch("/assets/<asset_id>")
def update_asset(asset_id):
    require_integration_write("dcim")
    changes = request.get_json()
    if isinstance(changes, dict) and changes.keys() == {"name"}:
        changes = [{"op": "add", "path": "/name", "value": changes["name"]}]
    if not isinstance(changes, list) or len(changes) != 1:
        raise BadRequest("Provide one asset name update")
    operation = changes[0]
    if (
        not isinstance(operation, dict)
        or operation.keys() != {"op", "path", "value"}
        or operation["op"] not in ("add", "replace")
        or operation["path"] != "/name"
    ):
        raise BadRequest("Only the asset display name can be updated here")
    text_field(operation["value"], "asset name")
    if error := _ensure_dcim_auth():
        return error, 503
    return jsonify(
        status="success", data=dcim_manager.client.update_asset(asset_id, changes)
    )


@dcim_api.post("/assets/bulk/search")
def bulk_search_assets():
    data = object_body()
    criteria = data.get("search_criteria")
    details = boolean_option(data.get("include_details", False))
    if not isinstance(criteria, list) or not 1 <= len(criteria) <= 100:
        raise BadRequest("Provide between one and 100 search entries")
    searches = []
    for entry in criteria:
        if not isinstance(entry, dict) or entry.keys() - {"q", "type"}:
            raise BadRequest("Invalid search entry")
        params = {"q": text_field(entry.get("q"), "query")}
        if "type" in entry:
            params["type"] = text_field(entry["type"], "asset type")
        searches.append(params)
    if error := _ensure_dcim_auth():
        return error, 503
    results = []
    for params in searches:
        result = dcim_manager.client.search_asset(params, details)
        if result:
            results.append(result)
    return jsonify(status="success", data=results, total_found=len(results))
