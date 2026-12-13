"""Loopback-only application for the browser suite; external adapters are fixtures."""

import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock

from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

from omegaApp import create_app
from omegaApp.asset_registry import observe
from omegaApp.db import get_db, init_db
from omegaApp.work.store import encode, insert


def seed_orders(db):
    observe(db, "SRV2023001", "inventory")
    order = insert(
        db,
        title="הכנת אתר משני",
        status="in_progress",
        assignee="ops",
        state="synced",
        jira_id="101",
        jira_key="OPS-101",
        dcim_id="21",
        dcim_key="WO-21",
        baseline=encode(
            {
                "title": "הכנת אתר משני",
                "status": "in_progress",
                "serial": "",
                "assignee": "ops",
            }
        ),
    )
    snapshot = {"title": "בדיקת יתירות", "serial": "LAB-02", "assignee": "tester"}
    insert(
        db,
        parent_id=order,
        state="conflict",
        **snapshot,
        jira_id="102",
        jira_key="OPS-102",
        dcim_id="22",
        dcim_key="WO-22",
        baseline=encode({**snapshot, "status": "in_progress"}),
        jira_snapshot=encode(
            {
                **snapshot,
                "status": "open",
                "ref": "102",
                "key": "OPS-102",
                "parent": "101",
                "token": "",
                "revision": "1",
            }
        ),
        dcim_snapshot=encode(
            {
                **snapshot,
                "status": "done",
                "assignee": "dcim-tester",
                "ref": "22",
                "key": "WO-22",
                "parent": "21",
                "token": "",
                "revision": "2",
            }
        ),
    )
    insert(
        db,
        parent_id=order,
        title="עדכון מיקום",
        status="done",
        assignee="ops",
        state="synced",
        jira_id="103",
        jira_key="OPS-103",
        dcim_id="23",
        dcim_key="WO-23",
    )
    insert(
        db,
        title="פירוק שרת בדיקות",
        serial="SRV2023001",
        assignee="ops",
        state="synced",
        jira_id="104",
        jira_key="OPS-104",
        dcim_id="24",
        dcim_key="WO-24",
        baseline=encode(
            {
                "title": "פירוק שרת בדיקות",
                "status": "open",
                "serial": "SRV2023001",
                "assignee": "ops",
            }
        ),
    )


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
            "WORK_SYNC_ENABLED": True,
            "WORK_TEMPLATES": {"בדיקות אתר": ["סקירת דרישות", "הכנת דוח"]},
            "WORK_JIRA": {"project": "OPS", "type": "10001", "subtask_type": "10002"},
            "WORK_DCIM": {"scope": "test"},
            "WORK_USERS": {"tester": "tester"},
            "WORK_ASSIGNEES": {"tester": "dcim-tester", "ops": "ops"},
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
        with get_db() as db:
            seed_orders(db)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    print(f"READY {server.server_port}", flush=True)
    server.serve_forever()
