"""Register the web application's entry points."""

from .. import automations, duty_roster, omega, panel, powerConsumer
from ..asset_registry import asset_registry
from ..modules import issues, server_manager
from ..work.cli import work
from . import automations_api, chat
from .asset_detail import asset_detail
from .asset_list import asset_list
from .campaigns import campaigns
from .dcim_api import dcim_api
from .events import events
from .handoff import handoff
from .log_viewer import log_viewer
from .server_context import server_context
from .server_dashboard import server_dashboard
from .topology import topology


def register_blueprints(app):
    for blueprint in (
        work,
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
        asset_detail,
        asset_list,
        asset_registry,
        topology,
        handoff,
        events,
        campaigns,
        server_context,
        log_viewer,
    ):
        app.register_blueprint(blueprint)
    app.add_url_rule("/", endpoint="index", build_only=True)
