from flask import Blueprint, jsonify, request, current_app, g
from typing import Dict
from omegaApp.db import get_db
from omegaApp.modules import update_firmware_server
from omegaApp.logger_manager import LoggerManager

logger = LoggerManager().get_logger()

bp = Blueprint("automations_api", __name__, url_prefix="/api/automations")


@bp.post("/check-text")
async def check_text():
    text = request.get_json().get("text")
    if not isinstance(text, str) or not text.strip():
        return jsonify(status="error", message="לא התקבל טקסט לבדיקה"), 400
    try:
        result = await current_app.llm_client.generate_response(
            [
                {
                    "role": "system",
                    "content": """אתה עורך לשוני מומחה בעברית. תפקידך:
1. לתקן שגיאות כתיב ודקדוק
2. לשפר את התחביר כך שיהיה תקני ובהיר
3. לשמור על המשמעות המקורית של הטקסט
4. לא לשנות מונחים מקצועיים או ראשי תיבות
5. לא להוסיף או להסיר מידע מהותי
6. לשמור על סגנון הכתיבה המקורי 

החזר רק את הטקסט המתוקן, ללא הסברים או הערות נוספות.""",
                },
                {"role": "user", "content": text},
            ]
        )
        return jsonify(status="success", result=result)
    except Exception:
        return jsonify(status="error", message="שירות המודל אינו זמין"), 502


MOCK_SERVERS = {
    "name": {
        "server1": {
            "domain": "central.cisco.com",
            "usr_lbl": "Server server1",
            "dn": "DN123456",
            "serial": "SN123",
            "name": "TLV",
            "version": "1.1.0",
        },
        "server2": {
            "domain": "central.cisco.com",
            "usr_lbl": "Server server2",
            "dn": "DN789012",
            "serial": "SN456",
            "name": "JLM",
            "version": "1.2.0",
        },
    },
    "serial_number": {
        "SN123": {
            "domain": "central.cisco.com",
            "usr_lbl": "Server server1",
            "dn": "DN123456",
            "serial": "SN123",
            "name": "TLV",
            "version": "1.1.0",
        },
        "SN456": {
            "domain": "central.cisco.com",
            "usr_lbl": "Server server2",
            "dn": "DN789012",
            "serial": "SN456",
            "name": "JLM",
            "version": "1.2.0",
        },
    },
    "location": {
        "TLV": [
            {
                "domain": "central.cisco.com",
                "usr_lbl": "Server server1",
                "dn": "DN123456",
                "serial": "SN123",
                "name": "TLV",
                "version": "1.1.0",
            }
        ],
        "JLM": [
            {
                "domain": "central.cisco.com",
                "usr_lbl": "Server server2",
                "dn": "DN789012",
                "serial": "SN456",
                "name": "JLM",
                "version": "1.2.0",
            }
        ],
    },
}

MOCK_FIRMWARE_LIST = [
    {"name": "4.2.1", "blade_bundle_version": "4.2.0", "rack_bundle_version": "4.2.0"},
    {"name": "4.2.2", "blade_bundle_version": "4.2.1", "rack_bundle_version": "4.2.1"},
    {"name": "4.2.3", "blade_bundle_version": "4.2.2", "rack_bundle_version": "4.2.2"},
]


async def search_server(criteria: str, query: str) -> Dict:
    """
    Search for a server using the specified criteria and query.
    Can be used both as a module function and through the API.

    Args:
        criteria: The search criteria ('name', 'id', 'serial', 'location')
        query: The search term

    Returns:
        Dict with status, data and response message
    """
    try:
        criteria = {"serial": "serial_number", "id": "serial_number"}.get(
            criteria, criteria
        )
        if (
            criteria not in MOCK_SERVERS
            or not isinstance(query, str)
            or not query.strip()
        ):
            return {"status": "invalid", "response": "חסר סוג חיפוש או ערך תקין"}
        if current_app.config.get("USE_FIXTURES", False):
            if criteria in MOCK_SERVERS and query in MOCK_SERVERS[criteria]:
                return {"status": "success", "data": MOCK_SERVERS[criteria][query]}

            return {"status": "not_found", "response": "לא נמצא שרת"}

        return update_firmware_server.lookup_server(criteria, query)
    except ValueError:
        return {"status": "invalid", "response": "ערך חיפוש לא תקין"}
    except Exception as e:
        logger.error(f"Error searching server: {str(e)}")
        return {
            "status": "error",
            "error": str(e),
            "response": "אירעה שגיאה בחיפוש השרת",
        }


async def get_firmware_versions() -> Dict:
    """
    Get available firmware versions for a server.
    Can be used both as a module function and through the API.


    Returns:
        Dict with status, data and response message
    """
    try:
        logger.info(f"Getting firmware versions")

        if current_app.config.get("USE_FIXTURES", False):
            versions = MOCK_FIRMWARE_LIST
        else:
            versions = update_firmware_server.get_firmware_list()

        return {
            "status": "success",
            "data": versions,
            "response": f"הגרסאות הזמינות הן: {', '.join(v['name'] for v in versions)}",
        }
    except Exception as e:
        logger.error(f"Error getting firmware versions: {str(e)}")
        return {
            "status": "error",
            "error": str(e),
            "response": "אירעה שגיאה בקבלת גרסאות הקושחה",
        }


async def prepare_automation(automation_type: str, params: Dict) -> Dict:
    """
    Prepare server upgrade automation.
    Can be used both as a module function and through the API.

    Args:
        automation_type: Type of automation (e.g. 'server_upgrade')
        params: Dictionary of automation parameters

    Returns:
        Dict with status, data and response message
    """
    try:
        # Create automation instance
        automationManager = current_app.automationManager
        server_data = automationManager.prepare_automation(automation_type, params)

        return {
            "status": "success",
            "data": server_data,
            "response": f"הכנתי את תהליך השדרוג עבור שרת {params['server_name']}",
        }

    except Exception as e:
        logger.error(f"Error preparing automation: {str(e)}")
        return {
            "status": "error",
            "error": str(e),
            "response": "אירעה שגיאה בהכנת תהליך השדרוג",
        }


@bp.route("/prepare-automation", methods=["POST"])
async def prepare_automation_api():
    """API endpoint for preparing automation"""
    try:
        data = request.get_json()
        if not data:
            return jsonify(
                {"status": "error", "response": "לא התקבלו נתונים בבקשה"}
            ), 400

        automation_type = data.get("automation_type")
        if not automation_type:
            return jsonify(
                {"status": "error", "response": "לא צוין סוג האוטומציה"}
            ), 400

        params = data.get("params", {})

        if not params or not isinstance(params, dict):
            return jsonify({"status": "error", "response": "חסרים פרמטרים נדרשים"}), 400

        result = await prepare_automation(automation_type, params)

        # Log the result for debugging

        return jsonify(result), 200 if result["status"] == "success" else 400

    except Exception as e:
        logger.error(f"API error preparing automation: {str(e)}")
        return jsonify(
            {
                "status": "error",
                "error": str(e),
                "response": "אירעה שגיאה בהכנת האוטומציה",
            }
        ), 500


@bp.route("/start-automation", methods=["POST"])
async def start_automation_api():
    """API endpoint for starting automation"""
    data = request.get_json()
    status = current_app.automationManager.change_state(
        data.get("instance_id"), "start", data.get("automation_type")
    )
    return jsonify(
        status="success",
        data={"instance_id": data.get("instance_id"), "status": status},
    ), 202


@bp.route("/search_server", methods=["POST"])
async def search_server_api():
    """API endpoint for server search"""
    try:
        data = request.get_json()
        criteria = data.get("search_type")
        query = data.get("search_term")

        result = await search_server(criteria, query)
        return jsonify(result), {"success": 200, "not_found": 404, "invalid": 400}.get(
            result["status"], 502
        )

    except Exception as e:
        logger.error(f"API error searching server: {str(e)}")
        return jsonify(
            {"status": "error", "error": str(e), "response": "אירעה שגיאה בחיפוש"}
        ), 500


@bp.route("/pull-fw-list-package", methods=["GET"])
async def get_firmware_versions_api():
    """API endpoint for getting firmware versions"""
    try:
        result = await get_firmware_versions()
        return jsonify(result), 200 if result["status"] == "success" else 502

    except Exception as e:
        logger.error(f"API error getting firmware versions: {str(e)}")
        return jsonify(
            {"status": "error", "error": str(e), "response": "אירעה שגיאה בקבלת גרסאות"}
        ), 500


@bp.route("/list")
def get_automations():
    try:
        user_id = g.username

        logger.info(f"Getting automations for user: {user_id}")

        db = get_db()
        cursor = db.execute(
            "SELECT * FROM automations WHERE user_id = ? AND isTracked = ?",
            (user_id, True),
        ).fetchall()
        db.commit()

        user_automations = {
            row["instance_id"]: dict(row) for row in cursor if row["isTracked"]
        }

        return jsonify(user_automations)

    except Exception as e:
        logger.error(f"Error getting automations list: {e}")
        return jsonify({"error": f"Error getting automations: {str(e)}"}), 500


@bp.route("/unTrack_automation", methods=["POST"])
def unTrack_automation():
    instance_id = request.json.get("instance_id")

    if not instance_id:
        return jsonify({"error": "Missing instance_id"}), 400

    try:
        db = get_db()
        changed = db.execute(
            "UPDATE automations SET isTracked = ? WHERE instance_id = ? AND user_id = ?",
            (False, instance_id, g.username),
        )
        db.commit()

        if not changed.rowcount:
            return jsonify(error="Automation not found"), 404
        return (jsonify({"message": "Automation unTracked successfully"})), 200

    except Exception as e:
        logger.error(f"Unexpected error: {str(e)}")
        return jsonify(error="Database operation failed"), 500


@bp.route("/stop-automation", methods=["POST"])
def stop_automation():
    instance_id = request.json.get("instance_id")

    if not instance_id:
        return jsonify({"error": "Missing instance_id"}), 400

    status = current_app.automationManager.change_state(instance_id, "stop")
    return jsonify(status=status), 202 if status == "stopping" else 200
