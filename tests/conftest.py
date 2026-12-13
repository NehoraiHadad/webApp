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
            "DELL_IDRAC_TARGETS": {},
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
def local_https(tmp_path, monkeypatch):
    """Run an HTTPS fixture with a certificate trusted only by the test client."""
    binary = shutil.which("openssl")
    if not binary:
        pytest.skip("Local HTTPS integration tests require openssl")
    no_proxy = os.getenv("no_proxy", os.getenv("NO_PROXY", ""))
    bypass = ",".join(filter(None, (no_proxy, "ucs-central.test", "127.0.0.1")))
    monkeypatch.setenv("NO_PROXY", bypass)
    monkeypatch.setenv("no_proxy", bypass)
    running = []

    def start(handler, *, name="127.0.0.1"):
        stem = f"{name}-{len(running)}"
        key, cert = tmp_path / f"{stem}-key.pem", tmp_path / f"{stem}-cert.pem"
        san = f"IP:{name}" if name == "127.0.0.1" else f"DNS:{name}"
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
                f"/CN={name}",
                "-addext",
                f"subjectAltName={san}",
                "-keyout",
                str(key),
                "-out",
                str(cert),
            ],
            check=True,
            capture_output=True,
        )
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        running.append((server, thread))
        thread.start()
        return server.server_port, str(cert)

    yield start
    for server, thread in running:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.fixture
def ucs_https(local_https, monkeypatch):
    """Keep the UCS SDK's HTTPS port and hostname at the XML endpoint."""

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

        host = "ucs-central.test"
        local_port, cert = local_https(Handler, name=host)
        resolve = socket.getaddrinfo

        def local_resolution(name, port, *args, **kwargs):
            if name in (host, "127.0.0.1") and port == 443:
                return resolve("127.0.0.1", local_port, *args, **kwargs)
            return resolve(name, port, *args, **kwargs)

        monkeypatch.setattr(socket, "getaddrinfo", local_resolution)
        return host, cert

    return serve
