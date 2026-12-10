"""Application factory and configuration."""

import json
import os
import secrets
import tempfile
from pathlib import Path
from dotenv import load_dotenv
from flask import Flask, jsonify
from werkzeug.exceptions import HTTPException

from . import db
from .auth import DCIMTransport
from .automation_manager import AutomationManager
from .llm_client import LLMClient
from .logger_manager import LoggerManager
from .modules.dcim_client import check_dcim
from .panel_ports import sync_ports
from .security import authorize


def session_key(instance):
    keyfile = instance / ".session-key"
    if not keyfile.exists():
        with tempfile.NamedTemporaryFile(dir=instance, mode="w") as tmp:
            tmp.write(secrets.token_hex(32))
            tmp.flush()
            try:
                os.link(tmp.name, keyfile)
            except FileExistsError:
                pass
    return keyfile.read_text().strip()


def create_app(test_config=None):
    load_dotenv()
    instance_dir = os.getenv("OMEGA_INSTANCE")
    app = Flask(__name__, instance_relative_config=True, instance_path=instance_dir)
    app.config.from_mapping(
        SECRET_KEY=os.getenv("SECRET_KEY"),
        ACCOUNTS=json.loads(os.getenv("OMEGA_ACCOUNTS", "{}")),
        DCIM_CA=os.getenv("DCIM_CA") or True,
        READ_POSTS={
            "chat.handle_message",
            "chat.clear_conversation_state",
            "panels.get_panels",
            "panels.find_routes",
            "server_dashboard.analyze_servers_dcim",
            "powerConsumer.search",
            "server_manager.search",
            "dcim_api.search_assets_api",
            "dcim_api.search_servers_api",
            "dcim_api.bulk_search_assets",
            "automations_api.search_server_api",
        },
        MAX_CONTENT_LENGTH=1024 * 1024,
        DATABASE=os.getenv(
            "OMEGA_DATABASE", os.path.join(app.instance_path, "omegaapp.sqlite")
        ),
        IP_CENTRAL=os.environ.get("CENTRAL"),
        USER_NAME_CENTRAL=os.environ.get("CENTRAL_USER_NAME"),
        PASSWORD_CENTRAL=os.getenv("CENTRAL_PASSWORD"),
        DCIM_BASE_URL=os.getenv("DCIM_BASE_URL"),
        DCIM_OPENAPI_FILE=os.getenv("DCIM_OPENAPI_FILE"),
        DCIM_PASSWORD=os.getenv("DCIM_PASSWORD"),
        DCIM_USER=os.getenv("DCIM_USER"),
        MODEL_NAME=os.getenv("MODEL_NAME"),
        MODEL_URL=os.getenv("MODEL_URL"),
        ROOM_NAMES=os.getenv("ROOM_NAMES", ""),
        SERVERS_DATA_DIR=os.getenv(
            "SERVERS_DATA_DIR", os.path.join(app.instance_path, "servers")
        ),
        JIRA_DEFAULT_PROJECT=os.getenv("JIRA_DEFAULT_PROJECT"),
        API_KEY=os.getenv("MODEL_API_KEY", ""),
    )

    if test_config is None:
        # load the instance config, if it exists, when not testing
        app.config.from_pyfile("config.py", silent=True)
    else:
        # load the test config if passed in
        app.config.from_mapping(test_config)

    instance = Path(app.instance_path)
    instance.mkdir(parents=True, exist_ok=True)
    if not app.config["SECRET_KEY"]:
        app.config["SECRET_KEY"] = session_key(instance)
    LoggerManager(config_file="logging.json")
    from .automations import translation_manager
    from .routes import register_blueprints
    from .server_upgrade import ServerUpgrade

    app.extensions["dcim_transport"] = DCIMTransport(app.config)
    app.llm_client = LLMClient(app.config["API_KEY"], app.config["MODEL_NAME"])
    app.automationManager = AutomationManager(app)
    app.automationManager.register_automation("server_upgrade", ServerUpgrade)
    app.before_request(authorize)
    db.init_app(app)
    app.cli.add_command(sync_ports)
    app.cli.add_command(check_dcim)
    register_blueprints(app)
    with app.app_context():
        translation_manager.refresh_translations()

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.description), error.code

    return app
