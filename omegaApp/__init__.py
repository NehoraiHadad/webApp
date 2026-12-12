"""Application factory and configuration."""

import os
import secrets
import tempfile
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from . import db
from .auth import DCIMTransport
from .automation_manager import AutomationManager
from .http_responses import register_responses
from .llm_client import LLMClient
from .logger_manager import LoggerManager
from .modules.dcim_client import check_dcim
from .modules.dell_inventory import DellInventory
from .operations import database_status, integration_check, operations
from .panel_ports import sync_ports
from .roster_service import validate_roster_config
from .security import allowed, authorize
from .settings import deployment_options, validate_platform_config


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
        DCIM_CA=os.getenv("DCIM_CA") or True,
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

    app.config.from_mapping(deployment_options())

    if test_config is None:
        # load the instance config, if it exists, when not testing
        app.config.from_pyfile("config.py", silent=True)
    else:
        # load the test config if passed in
        app.config.from_mapping(test_config)

    validate_platform_config(app.config)
    validate_roster_config(app.config)
    hops = app.config["TRUSTED_PROXY_HOPS"]
    if hops:
        app.wsgi_app = ProxyFix(
            app.wsgi_app, x_for=hops, x_proto=hops, x_host=hops, x_prefix=hops
        )
    app.jinja_env.globals["allowed"] = allowed

    instance = Path(app.instance_path)
    instance.mkdir(parents=True, exist_ok=True)
    if not app.config["SECRET_KEY"]:
        app.config["SECRET_KEY"] = session_key(instance)
    LoggerManager(config_file="logging.json", log_file=app.config["LOG_FILE"])
    from .firmware_sync import firmware_sync
    from .routes import register_blueprints
    from .server_upgrade import ServerUpgrade

    app.extensions["dcim_transport"] = DCIMTransport(app.config)
    app.extensions["dell_inventory"] = DellInventory(app.config)
    app.llm_client = LLMClient(app.config["API_KEY"], app.config["MODEL_NAME"])
    app.automationManager = AutomationManager(app)
    app.automationManager.register_automation("server_upgrade", ServerUpgrade)
    app.automationManager.register_automation("dell_upgrade", ServerUpgrade)
    app.register_blueprint(firmware_sync)
    register_responses(app)
    app.before_request(authorize)
    db.init_app(app)
    app.cli.add_command(sync_ports)
    app.cli.add_command(check_dcim)
    app.cli.add_command(database_status)
    app.cli.add_command(integration_check)
    app.register_blueprint(operations)
    from . import providers

    providers.register(app)
    register_blueprints(app)

    return app
