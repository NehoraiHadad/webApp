"""HTTP contracts for explicitly configured Jira Cloud, Data Center and JSM."""

import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlsplit

import requests
from flask import has_app_context

from ..db import get_db


class JiraFailure(Exception):
    def __init__(self, code, message, status=502, retry_after=0, uncertain=False):
        super().__init__(message)
        self.code, self.status = code, status
        self.retry_after, self.uncertain = retry_after, uncertain


def quoted(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def wait_seconds(value):
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        try:
            return max(
                1,
                int((parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()),
            )
        except (TypeError, ValueError, OverflowError):
            return 60


def description_adf(text):
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": line}] if line else [],
            }
            for line in text.split("\n")
        ],
    }


def server_url(config):
    base = (config.get("JIRA_SERVER") or "").rstrip("/")
    parts = urlsplit(base)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        raise ValueError("Configure an HTTPS Jira server URL")
    return base


class JiraRest:
    def __init__(self, config):
        self.config = config
        self.cloud = config["JIRA_DEPLOYMENT"] == "cloud"
        self.url = server_url(config)
        self.platform = "/rest/api/3" if self.cloud else "/rest/api/2"
        self.session = requests.Session()
        token = config.get("JIRA_API_TOKEN")
        if not token or (self.cloud and not config.get("JIRA_EMAIL")):
            raise ValueError("Jira credentials are missing")
        if self.cloud:
            self.session.auth = (config["JIRA_EMAIL"], token)
        else:
            self.session.headers["Authorization"] = f"Bearer {token}"
        self.session.headers["Accept"] = "application/json"
        self.session.verify = config.get("JIRA_CA") or True
        self.correlation = config.get("JIRA_CORRELATION_FIELD") or "labels"
        if self.correlation != "labels" and not (
            self.correlation.startswith("customfield_")
            and self.correlation[12:].isdigit()
        ):
            raise ValueError("Invalid Jira correlation field")

    def request(self, method, path, *, mutation=False, array=False, **kwargs):
        scope = self.url
        db = get_db() if has_app_context() else None
        if db is not None:
            row = db.execute(
                "SELECT retry_at FROM jira_backoff WHERE scope=?", (scope,)
            ).fetchone()
            if row and row["retry_at"] > time.time():
                raise JiraFailure(
                    "jira_rate_limited",
                    "Jira rate limit reached",
                    429,
                    row["retry_at"] - int(time.time()),
                )
        try:
            response = self.session.request(
                method,
                self.url + path,
                timeout=(4, 25),
                allow_redirects=False,
                **kwargs,
            )
        except requests.RequestException as exc:
            raise JiraFailure(
                "jira_network", "Jira network request failed", uncertain=mutation
            ) from exc
        status = response.status_code
        if status == 429:
            delay = wait_seconds(response.headers.get("Retry-After"))
            if db is not None:
                with db:
                    db.execute(
                        """INSERT INTO jira_backoff(scope,retry_at) VALUES (?,?) ON CONFLICT(scope) DO UPDATE
                        SET retry_at=MAX(jira_backoff.retry_at,excluded.retry_at)""",
                        (scope, int(time.time()) + delay),
                    )
            raise JiraFailure(
                "jira_rate_limited",
                "Jira rate limit reached",
                429,
                delay,
            )
        if not 200 <= status < 300:
            code = {
                400: "jira_validation",
                401: "jira_auth",
                403: "jira_permission",
                404: "jira_not_found",
                409: "jira_conflict",
                422: "jira_validation",
            }.get(status, "jira_upstream")
            raise JiraFailure(
                code,
                "Jira rejected the operation" if status < 500 else "Jira service error",
                status if status in (400, 403, 404, 409, 422) else 502,
                uncertain=mutation and (status >= 500 or status == 408),
            )
        if status == 204:
            return {}
        try:
            data = response.json()
        except ValueError as exc:
            raise JiraFailure(
                "jira_response", "Invalid Jira response", uncertain=mutation
            ) from exc
        if not isinstance(data, list if array else dict):
            raise JiraFailure(
                "jira_response", "Invalid Jira response", uncertain=mutation
            )
        return data

    def projects(self):
        if not self.cloud:
            return self.request("GET", self.platform + "/project", array=True)
        items = []
        while True:
            start = len(items)
            page = self.request(
                "GET",
                self.platform + "/project/search",
                params={"startAt": start, "maxResults": 100},
            )
            rows = page.get("values")
            if page.get("startAt") != start or not isinstance(rows, list):
                raise JiraFailure("jira_response", "Invalid Jira project page")
            items.extend(rows)
            if page.get("isLast") is True or len(items) >= page.get(
                "total", float("inf")
            ):
                return items
            if not rows:
                raise JiraFailure("jira_pagination", "Incomplete Jira project page")

    def issue_pages(self, jql):
        fields = ["summary", "status", "priority", "created", "updated", "labels"]
        if self.correlation not in fields:
            fields.append(self.correlation)
        start = 0
        token = None
        used_tokens = set()
        while True:
            params = {"jql": jql, "fields": ",".join(fields), "maxResults": 100}
            if self.cloud:
                if token:
                    params["nextPageToken"] = token
                page = self.request("GET", self.platform + "/search/jql", params=params)
            else:
                page = self.request(
                    "GET",
                    self.platform + "/search",
                    params={**params, "startAt": start},
                )
            rows = page.get("issues")
            if not isinstance(rows, list):
                raise JiraFailure("jira_response", "Missing Jira search results")
            try:
                tickets = [self.ticket(row) for row in rows]
            except (KeyError, TypeError, ValueError) as exc:
                raise JiraFailure(
                    "jira_response", "Incomplete Jira ticket in search results"
                ) from exc
            if self.cloud:
                token = page.get("nextPageToken")
                if not token and page.get("isLast") is not False:
                    yield tickets
                    return
                if not token or token in used_tokens:
                    raise JiraFailure(
                        "jira_pagination", "Incomplete Jira search results"
                    )
                used_tokens.add(token)
            else:
                if page.get("startAt") != start or type(page.get("total")) is not int:
                    raise JiraFailure("jira_pagination", "Invalid Jira search offset")
                start += len(rows)
                if start >= page["total"]:
                    yield tickets
                    return
                if not rows:
                    raise JiraFailure(
                        "jira_pagination", "Incomplete Jira search results"
                    )
            yield tickets

    def ticket(self, row):
        if not row["id"] or not row["key"]:
            raise ValueError("Missing Jira identity")
        fields = row["fields"]
        status = fields["status"]
        labels = fields.get("labels") or []
        if self.correlation != "labels":
            labels = [fields[self.correlation]] if fields.get(self.correlation) else []
        return {
            "id": str(row["id"]),
            "key": row["key"],
            "summary": fields["summary"],
            "url": self.url + "/browse/" + quote(row["key"], safe=""),
            "category": status["statusCategory"]["key"],
            "labels": labels,
            "priority": (fields.get("priority") or {}).get("name"),
            "updated": fields["updated"],
            "created": fields.get("created"),
            "status": status["name"],
        }

    def reconcile(self, project, token):
        field = (
            "labels" if self.correlation == "labels" else f"cf[{self.correlation[12:]}]"
        )
        op = "=" if self.correlation == "labels" else "~"
        jql = f"project = {quoted(project)} AND {field} {op} {quoted(token)}"
        return [
            ticket
            for page in self.issue_pages(jql)
            for ticket in page
            if token in ticket["labels"]
        ]

    def create_fields(self, project_id, type_id):
        if self.cloud:
            pos = 0
            result = {}
            while True:
                page = self.request(
                    "GET",
                    self.platform
                    + f"/issue/createmeta/{quote(project_id, safe='')}/issuetypes/{quote(type_id, safe='')}",
                    params={"startAt": pos, "maxResults": 100},
                )
                rows = page.get("fields", page.get("values"))
                if not isinstance(rows, list):
                    raise JiraFailure("jira_metadata", "Invalid Jira creation metadata")
                result.update((r["fieldId"], r) for r in rows)
                pos += len(rows)
                if page.get("startAt", pos - len(rows)) != pos - len(rows):
                    raise JiraFailure("jira_metadata", "Invalid Jira metadata offset")
                if page.get("isLast") is True or pos >= page.get("total", float("inf")):
                    return result
                if not rows:
                    raise JiraFailure(
                        "jira_metadata", "Incomplete Jira creation metadata"
                    )
        page = self.request(
            "GET",
            self.platform + "/issue/createmeta",
            params={
                "projectIds": project_id,
                "issuetypeIds": type_id,
                "expand": "projects.issuetypes.fields",
            },
        )
        for project in page.get("projects", []):
            for kind in project.get("issuetypes", []):
                if str(project["id"]) == project_id and str(kind["id"]) == type_id:
                    return kind["fields"]
        raise JiraFailure("jira_metadata", "Project issue type is unavailable", 422)

    def creation_payload(self, summary, description, token, hardware_type=None):
        project_id = str(self.config.get("JIRA_PROJECT_ID") or "")
        type_id = str(self.config.get("JIRA_ISSUE_TYPE_ID") or "")
        desk = str(self.config.get("JIRA_SERVICE_DESK_ID") or "")
        request_type = str(self.config.get("JIRA_REQUEST_TYPE_ID") or "")
        if bool(desk) != bool(request_type):
            raise JiraFailure("jira_configuration", "Configure both JSM IDs", 422)
        fields = dict(self.config.get("JIRA_REQUIRED_FIELDS") or {})
        fields.update(summary=summary, description=description)
        fields[self.correlation] = [token] if self.correlation == "labels" else token
        epic = (self.config.get("JIRA_EPIC_MAP") or {}).get(
            (hardware_type or "").upper()
        )
        if epic:
            field = self.config.get("JIRA_EPIC_FIELD") or "parent"
            fields[field] = {"key": epic} if field == "parent" else epic
        if desk:
            meta = self.request(
                "GET",
                f"/rest/servicedeskapi/servicedesk/{quote(desk, safe='')}/requesttype/{quote(request_type, safe='')}/field",
            )
            allowed = {row["fieldId"]: row for row in meta["requestTypeFields"]}
            path = "/rest/servicedeskapi/request"
            payload = {
                "serviceDeskId": desk,
                "requestTypeId": request_type,
                "requestFieldValues": fields,
            }
        else:
            if not project_id or not type_id:
                raise JiraFailure(
                    "jira_configuration",
                    "Configure Jira project and issue type IDs",
                    422,
                )
            allowed = self.create_fields(project_id, type_id)
            if self.cloud:
                fields["description"] = description_adf(description)
            path = self.platform + "/issue"
            payload = {
                "fields": {
                    **fields,
                    "project": {"id": project_id},
                    "issuetype": {"id": type_id},
                }
            }
        if fields.keys() - allowed.keys() or any(
            v.get("required")
            and not v.get("hasDefaultValue")
            and not v.get("defaultValues")
            and k not in fields
            and k not in ("project", "issuetype")
            for k, v in allowed.items()
        ):
            raise JiraFailure(
                "jira_metadata",
                "Required or unavailable Jira fields must be configured",
                422,
            )
        return path, payload

    def create(self, summary, description, token, hardware_type=None):
        try:
            path, payload = self.creation_payload(
                summary, description, token, hardware_type
            )
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise JiraFailure(
                "jira_metadata",
                "Invalid Jira creation metadata or field configuration",
                422,
            ) from exc
        desk = "serviceDeskId" in payload
        response = self.request("POST", path, json=payload, mutation=True)
        key = response.get("issueKey" if desk else "key")
        rid = response.get("issueId" if desk else "id")
        if not key or not rid:
            raise JiraFailure(
                "jira_response",
                "Jira creation returned no issue identifier",
                uncertain=True,
            )
        return {
            "success": True,
            "issue_key": key,
            "issue_id": str(rid),
            "url": self.url + "/browse/" + quote(key, safe=""),
        }

    def transitions(self, issue_id):
        path = (
            self.platform + "/issue/" + quote(str(issue_id), safe="") + "/transitions"
        )
        return self.request("GET", path)["transitions"]
