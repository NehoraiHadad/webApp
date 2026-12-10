import pytest
from werkzeug.security import generate_password_hash

from omegaApp import create_app
from omegaApp.db import init_db


@pytest.fixture
def app(tmp_path):
    accounts = {
        name: {"role": role}
        for name, role in (
            ("alice", "admin"),
            ("bob", "operator"),
            ("reader", "reader"),
        )
    }
    accounts["alice"]["password_hash"] = generate_password_hash("fixture")
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test",
            "USE_FIXTURES": True,
            "DATABASE": str(tmp_path / "db.sqlite"),
            "SERVERS_DATA_DIR": str(tmp_path / "inventory"),
            "ACCOUNTS": accounts,
            "DCIM_BASE_URL": None,
        }
    )
    with app.app_context():
        init_db()
    return app


@pytest.fixture
def client(app):
    client = app.test_client()
    client.environ_base["REMOTE_USER"] = "alice"
    return client
