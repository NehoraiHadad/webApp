"""Register the web application's entry points."""

from .. import automations, duty_roster, omega, panel, powerConsumer
from ..modules import issues, server_manager
from . import automations_api, chat
from .dcim_api import dcim_api
from .log_viewer import log_viewer
from .server_context import server_context
from .server_dashboard import server_dashboard


def register_blueprints(app):
    for blueprint in (
        omega.bp,
        panel.bp,
        powerConsumer.bp,
        automations.bp,
        duty_roster.bp,
        issues.bp,
        server_manager.bp,
        chat.bp,
        dcim_api,
        automations_api.bp,
        server_dashboard,
        server_context,
        log_viewer,
    ):
        app.register_blueprint(blueprint)
    app.add_url_rule("/", endpoint="index", build_only=True)
