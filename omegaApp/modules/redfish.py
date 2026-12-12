"""Bounded HTTPS reads and a single, non-retried Redfish SimpleUpdate action."""

import json
import re
import time
from urllib.parse import unquote, urlsplit

import requests

ROOT = "/redfish/v1/"
SIMPLE_UPDATE = ROOT + "UpdateService/Actions/UpdateService.SimpleUpdate"


class RedfishError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def https_url(value):
    if not isinstance(value, str) or any(
        char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value
    ):
        raise ValueError("Expected an HTTPS URL")
    url = urlsplit(value)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.fragment
        or "\\" in url.netloc
        or "%" in url.netloc
        or url.port == 0
    ):
        raise ValueError("Expected an HTTPS URL without embedded credentials")
    return url


def reference(resource, key):
    target = resource.get(key)
    if target is None:
        return None
    if not isinstance(target, dict) or not isinstance(target.get("@odata.id"), str):
        raise RedfishError("invalid_response")
    return target["@odata.id"]


class RedfishClient:
    def __init__(self, session, origin, ca):
        self.session = session
        self.origin = origin
        self.address = https_url(origin)
        if not (ca is True or isinstance(ca, str) and ca.strip()):
            raise ValueError("Redfish TLS verification is required")
        self.ca = ca
        self.deadline = time.monotonic() + 18
        self.remaining_requests = 128

    def resource_url(self, value):
        if (
            not isinstance(value, str)
            or not value
            or any(char.isspace() or ord(char) < 32 for char in value)
        ):
            raise RedfishError("invalid_link")
        try:
            url = urlsplit(value)
            if url.scheme or url.netloc:
                absolute = https_url(value)
                if (absolute.hostname, absolute.port or 443) != (
                    self.address.hostname,
                    self.address.port or 443,
                ):
                    raise RedfishError("invalid_link")
        except ValueError as error:
            raise RedfishError("invalid_link") from error
        path = unquote(url.path)
        if (
            url.fragment
            or (path != ROOT.rstrip("/") and not path.startswith(ROOT))
            or any(char in path for char in ("\\", "%", "?", "#"))
            or any(ord(char) < 32 for char in path)
            or "//" in path
            or any(part in (".", "..") for part in path.split("/"))
        ):
            raise RedfishError("invalid_link")
        return self.origin + url.path + ("?" + url.query if url.query else "")

    def get(self, resource):
        return self._request(resource)

    def simple_update(self, image_uri):
        # Dell returns a monitor or job link. Read the persistent Task resource
        # by ID instead of treating a monitor's final HTTP status as success.
        location = self._request(
            SIMPLE_UPDATE,
            payload={
                "ImageURI": image_uri,
                "TransferProtocol": "HTTPS",
                "@Redfish.OperationApplyTime": "OnReset",
            },
        )
        path = urlsplit(self.resource_url(location)).path
        match = re.fullmatch(
            r"/redfish/v1/(?:TaskService/(?:Tasks|TaskMonitors)|JobService/Jobs|"
            r"Managers/iDRAC\.Embedded\.1/Jobs)/([A-Za-z0-9_-]{1,128})",
            path,
        )
        if not match:
            raise RedfishError("invalid_task")
        return ROOT + "TaskService/Tasks/" + match[1]

    def _request(self, resource, payload=None):
        url = self.resource_url(resource)
        remaining = self.deadline - time.monotonic()
        if self.remaining_requests <= 0 or remaining <= 0:
            raise RedfishError("read_limit")
        self.remaining_requests -= 1
        try:
            with self.session.request(
                "GET" if payload is None else "POST",
                url,
                json=payload,
                verify=self.ca,
                headers={"Accept": "application/json"},
                timeout=(min(3, remaining), min(6, remaining)),
                allow_redirects=False,
                stream=True,
            ) as response:
                if not 200 <= response.status_code < 300:
                    raise RedfishError(
                        {
                            401: "auth",
                            403: "forbidden",
                            404: "resource_unavailable",
                            429: "rate_limited",
                        }.get(response.status_code, "upstream")
                    )
                if payload is not None:
                    if response.status_code != 202:
                        raise RedfishError("invalid_task")
                    return response.headers.get("Location")
                data = bytearray()
                for chunk in response.iter_content(chunk_size=8192):
                    data.extend(chunk)
                    if len(data) > 1024 * 1024 or time.monotonic() >= self.deadline:
                        raise RedfishError("read_limit")
        except requests.exceptions.SSLError as error:
            raise RedfishError("tls") from error
        except (requests.RequestException, OSError) as error:
            raise RedfishError("network") from error
        try:
            result = json.loads(data)
        except (ValueError, RecursionError) as error:
            raise RedfishError("invalid_response") from error
        if not isinstance(result, dict):
            raise RedfishError("invalid_response")
        return result

    def members(self, collection, expanded_property):
        pages = set()
        members = set()
        expected = None
        while collection is not None:
            url = self.resource_url(collection)
            if url in pages:
                raise RedfishError("incomplete_collection")
            pages.add(url)
            page = self.get(collection)
            rows = page.get("Members")
            count = page.get("Members@odata.count")
            if not isinstance(rows, list) or (
                count is not None and (type(count) is not int or count < 0)
            ):
                raise RedfishError("invalid_response")
            if count is not None:
                expected = count if expected is None else max(count, expected)
            for row in rows:
                if not isinstance(row, dict):
                    raise RedfishError("invalid_response")
                resource = row.get("@odata.id")
                key = self.resource_url(resource)
                if key in members or len(members) >= 120:
                    raise RedfishError("incomplete_collection")
                members.add(key)
                yield row if expanded_property in row else self.get(resource)
            collection = page.get("Members@odata.nextLink")
        if expected is not None and expected != len(members):
            raise RedfishError("incomplete_collection")
