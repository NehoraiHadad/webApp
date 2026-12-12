from flask import Blueprint, current_app, g, jsonify, request
from werkzeug.exceptions import BadRequest

from omegaApp.automation_manager import owned_job, serialize_job
from omegaApp.db import get_db
from omegaApp.modules.automation_catalog import (
    MOCK_FIRMWARE_LIST,
    MOCK_SERVERS,
    get_firmware_versions,
    search_server,
)

__all__ = ["MOCK_FIRMWARE_LIST", "MOCK_SERVERS", "bp", "prepare_automation"]

bp = Blueprint("automations_api", __name__, url_prefix="/api/automations")


def json_body():
    data = request.get_json()
    if not isinstance(data, dict):
        raise BadRequest("גוף הבקשה אינו תקין")
    return data


def job_id(body):
    value = body.get("instance_id")
    if not isinstance(value, str) or not value.strip():
        raise BadRequest("חסר מזהה משימה")
    return value


@bp.post("/check-text")
async def check_text():
    text = json_body().get("text")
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
    except Exception:  # noqa: BLE001 - model clients expose vendor-specific failures
        return jsonify(status="error", message="שירות המודל אינו זמין"), 502


async def prepare_automation(automation_type: str, params: dict) -> dict:
    """Create an owned draft. Approval requires a separate inventory preview."""
    try:
        job = current_app.automationManager.prepare_automation(automation_type, params)
    except (ValueError, TypeError):
        return {
            "status": "error",
            "response": "יש לבדוק את פרטי השרת ואת חבילת הקושחה שנבחרה",
        }
    return {
        "status": "success",
        "data": job,
        "response": f"הכנתי את תהליך השדרוג עבור שרת {job['server_name']}",
    }


@bp.post("/prepare-automation")
async def prepare_automation_api():
    data = json_body()
    result = await prepare_automation(data.get("automation_type"), data.get("params"))
    return jsonify(result), 200 if result["status"] == "success" else 400


@bp.post("/start-automation")
def start_automation_api():
    data = json_body()
    instance_id = job_id(data)
    status = current_app.automationManager.change_state(
        instance_id, "start", data.get("automation_type"), data.get("fingerprint")
    )
    return jsonify(
        status="success", data={"instance_id": instance_id, "status": status}
    ), 202


@bp.post("/search_server")
async def search_server_api():
    data = json_body()
    result = await search_server(
        data.get("search_type"), data.get("search_term"), data.get("provider", "ucs")
    )
    return jsonify(result), {
        "success": 200,
        "not_found": 404,
        "invalid": 400,
        "unavailable": 503,
    }.get(result["status"], 502)


@bp.get("/pull-fw-list-package")
async def get_firmware_versions_api():
    result = await get_firmware_versions(request.args.get("provider", "ucs"))
    return jsonify(result), {"success": 200, "invalid": 400}.get(result["status"], 502)


@bp.get("/list")
def get_automations():
    jobs = get_db().execute(
        """SELECT a.*, cj.campaign_id, f.status AS sync_status, f.attempts AS sync_attempts,
                  f.asset_id AS sync_asset
           FROM automations a LEFT JOIN firmware_sync f USING(instance_id)
           LEFT JOIN campaign_jobs cj USING(instance_id)
           WHERE a.user_id=? AND a.isTracked=1""",
        (g.username,),
    )
    return jsonify({row["instance_id"]: serialize_job(row) for row in jobs})


@bp.post("/unTrack_automation")
def unTrack_automation():
    instance_id = job_id(json_body())
    with get_db() as db:
        changed = db.execute(
            "UPDATE automations SET isTracked = 0 WHERE instance_id = ? AND user_id = ?",
            (instance_id, g.username),
        )
        if not changed.rowcount:
            return jsonify(error="Automation not found"), 404
    return jsonify(message="Automation unTracked successfully")


@bp.post("/stop-automation")
def stop_automation():
    instance_id = job_id(json_body())
    status = current_app.automationManager.change_state(instance_id, "stop")
    return jsonify(status=status), 202 if status == "stopping" else 200


@bp.post("/<job>/preview")
def preview(job):
    return jsonify(current_app.automationManager.preview(job))


@bp.post("/<job>/ack")
def acknowledge_automation(job):
    body = json_body()
    current_app.automationManager.acknowledge(
        job, body.get("fingerprint"), body.get("attempt"), body.get("wait_event")
    )
    return jsonify(status="acknowledged"), 202


@bp.get("/<job>/events")
def events(job):
    db = get_db()
    owned_job(db, job)
    return jsonify(
        [
            dict(row)
            for row in db.execute(
                "SELECT id,attempt,phase,message,actor,created_at FROM automation_events WHERE instance_id=? ORDER BY id",
                (job,),
            )
        ]
    )
