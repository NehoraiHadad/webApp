"""Exercise the SDK XML entry point against a local TLS endpoint."""

import threading

import pytest
import requests

from omegaApp.modules.ucs_transport import VerifiedUcscHandle


def test_verified_sdk_transport(app, ucs_https):
    received = []
    release = threading.Event()

    def respond(data):
        received.append(data)
        if data == b"wait":
            release.wait(3)
            return None
        return (302 if data == b"redirect" else 200), b"<reply/>"

    host, cert = ucs_https(respond)
    with app.app_context():
        app.config.update(UCS_CA_BUNDLE=cert, UCS_READ_TIMEOUT=0.2)
        handle = VerifiedUcscHandle(host, "operator", "fixture")
        assert handle.post_xml("<inventory/>") == b"<reply/>"
        assert received == [b"<inventory/>"]
        with pytest.raises(ConnectionError, match="302"):
            handle.post_xml("redirect")
        try:
            with pytest.raises(requests.exceptions.ReadTimeout):
                handle.post_xml("wait")
        finally:
            release.set()
        with pytest.raises(requests.exceptions.SSLError):
            VerifiedUcscHandle("127.0.0.1", "operator", "fixture").post_xml(
                "<inventory/>"
            )
        app.config["UCS_CA_BUNDLE"] = None
        with pytest.raises(requests.exceptions.SSLError):
            VerifiedUcscHandle(host, "operator", "fixture").post_xml("<inventory/>")
        assert len(received) == 3
