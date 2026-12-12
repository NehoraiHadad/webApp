"""Loopback-only application for the browser suite; external adapters are fixtures."""

import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock

from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

from omegaApp import create_app
from omegaApp.db import init_db

with tempfile.TemporaryDirectory() as root:
    folder = Path(root, "inventory")
    folder.mkdir()
    (folder / "example.json").write_text(
        '{"192.0.2.1":{"hostname":"demo","model":"PowerEdge R740","serial":"SRV2023001"}}'
    )
    app = create_app(
        {
            "DATABASE": str(Path(root, "database.sqlite")),
            "SECRET_KEY": "browser-tests",
            "SERVERS_DATA_DIR": str(folder),
            "USE_FIXTURES": True,
            "DCIM_BASE_URL": None,
            "DELL_IDRAC_TARGETS": {},
            "ACCOUNTS": {
                "tester": {
                    "role": "admin",
                    "password_hash": generate_password_hash(
                        os.environ["BROWSER_PASSWORD"]
                    ),
                }
            },
        }
    )
    app.llm_client.generate_response = AsyncMock(
        side_effect=['{"name":"chat"}', "תשובת בדיקה"]
    )
    with app.app_context():
        init_db()
    server = make_server("127.0.0.1", 0, app, threaded=True)
    print(f"READY {server.server_port}", flush=True)
    server.serve_forever()
