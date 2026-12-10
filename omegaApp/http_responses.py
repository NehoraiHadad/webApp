"""Request correlation and a compatible error envelope for Flask endpoints."""

from uuid import uuid4

from flask import g, jsonify, request
from werkzeug.exceptions import HTTPException


def request_id():
    if "request_id" not in g:
        g.request_id = uuid4().hex
    return g.request_id


ERROR_CODES = {
    400: "invalid_request",
    401: "authentication_required",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "invalid_data",
    429: "rate_limited",
    500: "internal_error",
    502: "upstream_error",
    503: "service_unavailable",
    504: "upstream_timeout",
}


def default_code(status):
    return ERROR_CODES.get(status, f"http_{status}")


def register_responses(app):
    app.before_request(request_id_context)

    @app.errorhandler(HTTPException)
    def http_error(error):
        response = error.get_response()
        body = jsonify(
            error=error.description if error.code != 500 else "אירעה שגיאה בשרת",
            code=getattr(error, "error_code", default_code(error.code)),
            request_id=request_id(),
        )
        response.set_data(body.get_data())
        response.mimetype = "application/json"
        return response

    @app.after_request
    def standard_response(response):
        if request.endpoint == "static":
            return response
        response.headers.setdefault("X-Request-ID", request_id())
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        if response.status_code < 400 or not response.is_json:
            return response
        payload = response.get_json(silent=True)
        if isinstance(payload, dict):
            if response.status_code == 500 and "code" not in payload:
                payload["error"] = "אירעה שגיאה בשרת"
            payload.setdefault("code", default_code(response.status_code))
            payload.setdefault("request_id", request_id())
            response.set_data(app.json.dumps(payload))
        return response


def request_id_context():
    request_id()
