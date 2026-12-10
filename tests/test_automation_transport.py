"""Exercise the SDK XML entry point against a local TLS endpoint."""

import shutil
import socket
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from omegaApp.modules.ucs_transport import VerifiedUcscHandle


@pytest.fixture
def tls_endpoint(tmp_path, monkeypatch):
    binary = shutil.which("openssl")
    if not binary:
        pytest.skip("Local TLS test requires openssl")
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
            "/CN=localhost",
            "-addext",
            "subjectAltName=DNS:localhost",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    received = []
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = self.rfile.read(int(self.headers["Content-Length"]))
            received.append((self.path, data))
            if data == b"wait":
                release.wait(3)
                return
            self.send_response(302 if data == b"redirect" else 200)
            self.end_headers()
            self.wfile.write(b"<reply/>")

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        # The vendor SDK mandates port 443. Redirect just the TCP resolution to
        # our ephemeral loopback port, retaining the original TLS hostname.
        resolve = socket.getaddrinfo

        def local_resolution(host, port, *args, **kwargs):
            assert host in ("localhost", "127.0.0.1")
            return resolve("127.0.0.1", server.server_port, *args, **kwargs)

        monkeypatch.setattr(socket, "getaddrinfo", local_resolution)
        monkeypatch.setenv("NO_PROXY", "*")
        try:
            yield str(cert), received
        finally:
            release.set()
            server.shutdown()
            thread.join(timeout=2)


def test_verified_sdk_transport(app, tls_endpoint):
    cert, received = tls_endpoint
    with app.app_context():
        app.config.update(UCS_CA_BUNDLE=cert, UCS_READ_TIMEOUT=0.2)
        handle = VerifiedUcscHandle("localhost", "operator", "fixture")
        assert handle.post_xml("<inventory/>") == b"<reply/>"
        assert received == [("/xmlIM/central-mgr", b"<inventory/>")]
        with pytest.raises(ConnectionError, match="302"):
            handle.post_xml("redirect")
        with pytest.raises(requests.exceptions.ReadTimeout):
            handle.post_xml("wait")
        with pytest.raises(requests.exceptions.SSLError):
            VerifiedUcscHandle("127.0.0.1", "operator", "fixture").post_xml(
                "<inventory/>"
            )
        app.config["UCS_CA_BUNDLE"] = None
        with pytest.raises(requests.exceptions.SSLError):
            VerifiedUcscHandle("localhost", "operator", "fixture").post_xml(
                "<inventory/>"
            )
        assert len(received) == 3
