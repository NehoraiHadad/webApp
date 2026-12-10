"""Server-side DCIM transport. Tokens never cross the application boundary."""

import threading
import time
from urllib.parse import quote

import requests
from flask import current_app


class DCIMTransport:
    def __init__(self, config):
        self.config = config
        self.base = (config.get("DCIM_BASE_URL") or "").rstrip("/")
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
            if not self.base.startswith("https://"):
                raise ValueError("Configure an HTTPS DCIM_BASE_URL")
            if not self.token or time.monotonic() >= self.expires:
                response = self.session().post(
                    self.base + "/authentication",
                    json={
                        "userName": self.config["DCIM_USER"],
                        "password": self.config["DCIM_PASSWORD"],
                    },
                    verify=self.verify,
                    timeout=(4, 15),
                )
                response.raise_for_status()
                self.token = response.json()["token"]
                self.expires = time.monotonic() + 240
            return {
                "Authorization": "bearer " + self.token,
                "Accept": "application/json",
            }

    def request(self, method, path, **kwargs):
        for attempt in range(2):
            response = self.session().request(
                method,
                self.base + "/" + path.lstrip("/"),
                headers=self.headers(),
                verify=self.verify,
                timeout=(4, 25),
                **kwargs,
            )
            if response.status_code != 401 or attempt:
                response.raise_for_status()
                return response
            with self.lock:
                self.expires = 0

    def asset(self, asset_id, method="GET", **kwargs):
        return self.request(
            method,
            "assets/" + quote(str(asset_id), safe=""),
            params={"include": "custom_properties"},
            **kwargs,
        )


def transport():
    return current_app.extensions["dcim_transport"]
