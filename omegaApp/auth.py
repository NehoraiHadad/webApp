"""Server-side DCIM transport. Tokens never cross the application boundary."""

import threading
import time
from urllib.parse import quote, urlsplit

import requests
from flask import current_app

from .modules.ita_search import SearchContract
from .security import require_integration_write


class DCIMTransport:
    def __init__(self, config):
        self.config = config
        self.base = (config.get("DCIM_BASE_URL") or "").rstrip("/")
        if self.base:
            url = urlsplit(self.base)
            if (
                url.scheme != "https"
                or not url.hostname
                or url.username
                or url.password
                or url.query
                or url.fragment
            ):
                raise ValueError(
                    "DCIM_BASE_URL must be an HTTPS server or API base URL"
                )
            if not url.path:
                self.base += "/api/current"
        self.contract_error = None
        try:
            self.search_contract = SearchContract.load(config.get("DCIM_OPENAPI_FILE"))
        except (AttributeError, KeyError, TypeError, ValueError, OSError):
            self.search_contract = SearchContract()
            self.contract_error = "Invalid or unreadable IT Advisor OpenAPI JSON"

        self.verify = config.get("DCIM_CA", True)
        self.token = None
        self.expires = 0
        self.lock = threading.Lock()
        self.local = threading.local()

    def session(self):
        if not hasattr(self.local, "session"):
            self.local.session = requests.Session()
        return self.local.session

    def headers(self):
        with self.lock:
            if self.contract_error:
                raise ValueError(self.contract_error)
            if self.verify is False:
                raise ValueError("DCIM TLS certificate verification is required")
            if not self.base.startswith("https://"):
                raise ValueError("Configure an HTTPS DCIM_BASE_URL")
            if not self.config.get("DCIM_USER") or not self.config.get("DCIM_PASSWORD"):
                raise ValueError("Configure IT Advisor credentials")
            if not self.token or time.monotonic() >= self.expires:
                response = self.session().post(
                    self.base + "/authentication",
                    json={
                        "userName": self.config["DCIM_USER"],
                        "password": self.config["DCIM_PASSWORD"],
                    },
                    verify=self.verify,
                    timeout=(4, 15),
                    allow_redirects=False,
                )
                self.check_response(response)
                payload = response.json()
                token = payload.get("token") if isinstance(payload, dict) else None
                if not isinstance(token, str) or not token.strip():
                    raise ValueError(
                        "ITA authentication response did not include a token"
                    )
                self.token = token
                self.expires = time.monotonic() + 240
            return {
                "Authorization": "bearer " + self.token,
                "Accept": "application/json",
            }

    @staticmethod
    def check_response(response):
        if 300 <= response.status_code < 400:
            raise requests.HTTPError(
                "Unexpected IT Advisor redirect", response=response
            )
        response.raise_for_status()

    def request(self, method, path, **kwargs):
        method = method.upper()
        read = method in ("GET", "HEAD", "OPTIONS")
        if not read:
            require_integration_write("dcim")
        extra_headers = kwargs.pop("headers", {})

        for attempt in range(2):
            headers = {**extra_headers, **self.headers()}
            response = self.session().request(
                method,
                self.base + "/" + path.lstrip("/"),
                headers=headers,
                allow_redirects=False,
                verify=self.verify,
                timeout=(4, 25),
                **kwargs,
            )
            if response.status_code == 401:
                with self.lock:
                    # A late response must not invalidate a newer session.
                    if headers["Authorization"] == f"bearer {self.token}":
                        self.expires = 0
                if read and not attempt:
                    continue
            self.check_response(response)
            return response

    def asset(self, asset_id, method="GET", **kwargs):
        return self.request(
            method,
            "assets/" + quote(str(asset_id), safe=""),
            params={"include": "custom_properties"},
            **kwargs,
        )


def transport():
    return current_app.extensions["dcim_transport"]
