"""Authentication and role checks at the Flask boundary."""

from flask import current_app, g, jsonify, request, session
from werkzeug.security import check_password_hash


def authorize():
    if request.endpoint in (None, "static"):
        return
    accounts = current_app.config["ACCOUNTS"]
    # REMOTE_USER is supplied by authenticated WSGI middleware, never by a client header.
    username = request.environ.get("REMOTE_USER")
    if not username:
        credentials = request.authorization
        if credentials and credentials.type.lower() == "basic":
            account = accounts.get(credentials.username, {})
            if account.get("password_hash") and check_password_hash(
                account["password_hash"], credentials.password or ""
            ):
                username = credentials.username
    role = accounts.get(username, {}).get("role")
    if role not in {"reader", "operator", "admin"}:
        return (
            jsonify(error="נדרשת הזדהות"),
            401,
            {"WWW-Authenticate": 'Basic realm="OmegaApp", charset="UTF-8"'},
        )
    g.username, g.role = username, role
    session.pop("authentication", None)  # Remove obsolete client-side DCIM credentials.
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        if request.headers.get("Sec-Fetch-Site") == "cross-site" or (
            request.origin and request.origin != request.host_url.rstrip("/")
        ):
            return jsonify(error="מקור בקשה לא מורשה"), 403
        if (
            role == "reader"
            and request.endpoint not in current_app.config["READ_POSTS"]
        ):
            return jsonify(error="נדרשת הרשאת מפעיל"), 403
    if request.blueprint == "log_viewer" and role != "admin":
        return jsonify(error="נדרשת הרשאת מנהל"), 403
