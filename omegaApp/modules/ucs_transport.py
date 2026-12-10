"""Route UCS Central XML requests through a verified, bounded HTTPS transport."""

from urllib.parse import urlsplit

import requests
from flask import current_app
from ucscsdk.ucschandle import UcscHandle


class VerifiedUcscHandle(UcscHandle):
    def __init__(self, hostname, username, password):
        super().__init__(hostname, username, password)
        self._hostname = hostname.casefold()
        self._trust = current_app.config.get("UCS_CA_BUNDLE") or True
        self._timeout = (
            float(current_app.config.get("UCS_CONNECT_TIMEOUT", 4)),
            float(current_app.config.get("UCS_READ_TIMEOUT", 25)),
        )

    def post(self, uri, data=None, read=True):
        target = urlsplit(uri)
        if (
            target.scheme != "https"
            or target.hostname != self._hostname
            or (target.port or 443) != 443
            or target.username is not None
            or not read
        ):
            raise ValueError("Unsupported UCS transport request")
        headers = {"Content-Type": "application/xml"}
        if self.cookie:
            headers["Cookie"] = "ucsm-cookie=" + self.cookie
        with requests.post(
            uri,
            data=data,
            headers=headers,
            verify=self._trust,
            timeout=self._timeout,
            allow_redirects=False,
        ) as response:
            if not 200 <= response.status_code < 300:
                raise ConnectionError(f"UCS returned HTTP {response.status_code}")
            return response.content
