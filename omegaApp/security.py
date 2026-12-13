"""Identity, endpoint permissions and independent integration write controls."""

from flask import current_app, g, request, session
from werkzeug.datastructures import WWWAuthenticate
from werkzeug.exceptions import Forbidden, ServiceUnavailable, Unauthorized
from werkzeug.security import check_password_hash

WRITE_PERMISSIONS = {
    "work.sync": "work.manage",
    "work.plan": "work.manage",
    "work.resolve": "work.manage",
    "asset_detail.update_lifecycle": "assets.edit",
    "events.rules": "app.read",
    "events.mark_read": "app.read",
    "handoff.save_note": "handoff.write",
    "campaigns.create": "automation.prepare",
    "campaigns.approve": "automation.execute",
    "campaigns.endorse": "automation.parallel_approve",
    "campaigns.cancel": "automation.execute",
    "panels.edit": "panels.edit",
    "panels.reserve_route": "panels.reserve",
    "panels.update_dcim": "panels.sync",
    "panels.get_all_panel_from_dcim": "panels.sync",
    "panels.refresh_translations": "panels.sync",
    "dcim_api.update_asset": "dcim.raw_write",
    "server_dashboard.update_server_dcim": "dcim.asset_write",
    "server_dashboard.update_servers_dcim": "dcim.asset_write",
    "issues.create_issue": "issues.edit",
    "issues.update_issue": "issues.edit",
    "issues.create_jira_ticket": "jira.create",
    "issues.sync_jira_issues": "jira.sync",
    "issues.transition_issue": "jira.transition",
    "duty_roster.add_member": "roster.members",
    "duty_roster.update_member": "roster.members",
    "duty_roster.delete_member": "roster.members",
    "duty_roster.add_constraint": "roster.constraints",
    "duty_roster.delete_constraint": "roster.constraints",
    "duty_roster.cleanup_inactive_constraints": "roster.constraints",
    "duty_roster.assign": "roster.assign",
    "duty_roster.delete_assignment": "roster.assign",
    "duty_roster.delete_assignments_range": "roster.assign",
    "duty_roster.auto_schedule": "roster.assign",
    "firmware_sync.retry": "dcim.asset_write",
    "automations_api.preview": "automation.prepare",
    "automations_api.prepare_automation_api": "automation.prepare",
    "automations_api.start_automation_api": "automation.execute",
    "automations_api.stop_automation": "automation.execute",
    "automations_api.acknowledge_automation": "automation.execute",
    "automations_api.unTrack_automation": "automation.prepare",
    "automations_api.check_text": "chat.use",
}

READ_POSTS = {
    "chat.handle_message": "chat.use",
    "chat.clear_conversation_state": "chat.use",
    "panels.get_panels": "app.read",
    "panels.find_routes": "app.read",
    "server_dashboard.analyze_servers_dcim": "dcim.search",
    "powerConsumer.search": "dcim.search",
    "server_manager.search": "dcim.search",
    "dcim_api.search_assets_api": "dcim.search",
    "dcim_api.search_servers_api": "dcim.search",
    "dcim_api.bulk_search_assets": "dcim.search",
    "automations_api.search_server_api": "automation.read",
}

READ_CAPABILITIES = frozenset(
    {"app.read", "automation.read", "dcim.search", "chat.use"}
)
OPERATOR_CAPABILITIES = READ_CAPABILITIES | (
    set(WRITE_PERMISSIONS.values()) - {"dcim.raw_write", "automation.parallel_approve"}
)
INTEGRATIONS = {"ucs", "dell", "dcim", "jira"}


class IntegrationWriteDisabled(ServiceUnavailable):
    error_code = "integration_write_disabled"


def integration_write_allowed(service):
    if service not in INTEGRATIONS:
        raise ValueError(f"Unknown integration {service}")
    value = current_app.config.get(f"{service.upper()}_WRITE_ENABLED")
    return current_app.testing if value is None else value is True


def require_integration_write(service):
    if not integration_write_allowed(service):
        raise IntegrationWriteDisabled("כתיבה לשירות החיצוני אינה מופעלת בסביבה זו")


def allowed(capability):
    return capability in getattr(g, "capabilities", ())


def permissions_for(account):
    if isinstance(account.get("capabilities"), list):
        return READ_CAPABILITIES | {
            value for value in account["capabilities"] if isinstance(value, str)
        }
    role = account["role"]
    if role == "admin":
        return OPERATOR_CAPABILITIES | {
            "automation.parallel",
            "automation.parallel_approve",
            "dcim.raw_write",
            "ops.read",
            "logs.read",
            "app.write",
        }
    if role == "operator":
        return OPERATOR_CAPABILITIES
    return READ_CAPABILITIES


def authorize():
    if request.endpoint in (None, "static", "operations.readiness"):
        return
    accounts = current_app.config["ACCOUNTS"]
    # REMOTE_USER is supplied by authenticated WSGI middleware, never by a client header.
    username = request.environ.get("REMOTE_USER")
    if not username:
        credentials = request.authorization
        if credentials and credentials.type.lower() == "basic":
            candidate = accounts.get(credentials.username, {})
            if candidate.get("password_hash") and check_password_hash(
                candidate["password_hash"], credentials.password or ""
            ):
                username = credentials.username
    account = accounts.get(username, {})
    role = account.get("role")
    if role not in {"reader", "operator", "admin"}:
        raise Unauthorized(
            "נדרשת הזדהות",
            www_authenticate=WWWAuthenticate(
                "basic", {"realm": "OmegaApp", "charset": "UTF-8"}
            ),
        )
    g.username, g.role = username, role
    g.capabilities = permissions_for(account)
    session.pop("authentication", None)
    if request.blueprint in {"log_viewer", "operations"}:
        permission = "logs.read" if request.blueprint == "log_viewer" else "ops.read"
        if not allowed(permission):
            raise Forbidden("נדרשת הרשאת מנהל")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        if request.headers.get("Sec-Fetch-Site") == "cross-site" or (
            request.origin and request.origin != request.host_url.rstrip("/")
        ):
            raise Forbidden("מקור בקשה לא מורשה")
        permission = READ_POSTS.get(request.endpoint) or WRITE_PERMISSIONS.get(
            request.endpoint, "app.write"
        )
        if not allowed(permission):
            raise Forbidden("אין הרשאה לביצוע הפעולה")
