import os
import shutil
import socket
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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


@pytest.fixture
def ucs_https(tmp_path, monkeypatch):
    """Serve local XML over TLS while keeping the SDK's HTTPS port and hostname."""
    binary = shutil.which("openssl")
    if not binary:
        pytest.skip("Local UCS TLS tests require openssl")
    host = "ucs-central.test"
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    subprocess.run(
        [
            binary,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            f"/CN={host}",
            "-addext",
            f"subjectAltName=DNS:{host}",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    no_proxy = os.getenv("no_proxy", os.getenv("NO_PROXY", ""))
    bypass = ",".join(filter(None, (no_proxy, host, "127.0.0.1")))
    monkeypatch.setenv("NO_PROXY", bypass)
    monkeypatch.setenv("no_proxy", bypass)
    resolve = socket.getaddrinfo

    def serve(respond):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                if self.path != "/xmlIM/central-mgr":
                    self.send_error(404)
                    return
                length = int(self.headers.get("Content-Length", 0))
                if not 1 <= length <= 65536:
                    self.send_error(400)
                    return
                reply = respond(self.rfile.read(length))
                if reply is None:
                    return
                status, body = reply
                self.send_response(status)
                self.send_header("Content-Type", "application/xml")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def local_resolution(name, port, *args, **kwargs):
            if name in (host, "127.0.0.1") and port == 443:
                return resolve("127.0.0.1", server.server_port, *args, **kwargs)
            return resolve(name, port, *args, **kwargs)

        monkeypatch.setattr(socket, "getaddrinfo", local_resolution)
        return server, thread

    running = []

    def start(respond):
        running.append(serve(respond))
        return host, str(cert)

    yield start
    for server, thread in running:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
