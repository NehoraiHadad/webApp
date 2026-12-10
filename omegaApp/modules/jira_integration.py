import os
from urllib.parse import quote

from flask import current_app, has_app_context
from jira import JIRA
from jira.exceptions import JIRAError
from requests import RequestException

from ..logger_manager import LoggerManager
from .jira_rest import JiraFailure, JiraRest, quoted, wait_seconds

logger = LoggerManager().get_logger()
JIRA_CLIENT_ERRORS = (
    JIRAError,
    JiraFailure,
    RequestException,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
)


class JiraIntegration:
    def __init__(self, config=None):
        self.config = (
            config
            if config is not None
            else (current_app.config if has_app_context() else {})
        )
        self.rest = None
        self.jira = None
        self.initialize_jira()

    def initialize_jira(self):
        """Initialize JIRA client with credentials"""
        try:
            deployment = self.config.get("JIRA_DEPLOYMENT") or "legacy"
            if deployment in ("cloud", "data_center"):
                self.rest = self.jira = JiraRest(self.config)
                return
            if deployment != "legacy":
                raise ValueError("Unsupported Jira deployment")
            # Legacy installations retain the SDK authentication contract.
            jira_server = os.getenv("JIRA_SERVER") or self.config.get("JIRA_SERVER")
            jira_email = os.getenv("JIRA_EMAIL") or self.config.get("JIRA_EMAIL")
            jira_api_token = os.getenv("JIRA_API_TOKEN") or self.config.get(
                "JIRA_API_TOKEN"
            )

            if not all([jira_server, jira_email, jira_api_token]):
                logger.debug("Jira credentials not configured")
                return

            self.jira = JIRA(
                server=jira_server,
                options={"verify": self.config.get("JIRA_CA") or True},
                timeout=(4, 25),
                max_retries=0,
                basic_auth=(jira_email, jira_api_token),
            )
        except JIRA_CLIENT_ERRORS as e:
            logger.warning("Jira client initialization failed (%s)", type(e).__name__)

    def create_issue(
        self,
        summary,
        description,
        project_key,
        hardware_type=None,
        issue_type="Incident",
        label=None,
    ):
        """Create a new JIRA incident and link it to appropriate epic"""
        try:
            if not self.jira:
                raise JiraFailure("jira_unavailable", "Jira unavailable", 503)

            if self.rest:
                return self.rest.create(summary, description, label, hardware_type)
            # Legacy installations use their configured issue type and project key.
            issue_dict = {
                "project": {"key": project_key},
                "summary": summary,
                "description": description,
                "issuetype": {"name": issue_type},
                "labels": [label] if label else [],
            }

            epic = (self.config.get("JIRA_EPIC_MAP") or {}).get(
                (hardware_type or "").upper()
            )
            if epic:
                field = self.config.get("JIRA_EPIC_FIELD") or "parent"
                issue_dict[field] = {"key": epic} if field == "parent" else epic
            new_issue = self.jira.create_issue(fields=issue_dict)

            # Ensure proper URL construction
            jira_url = new_issue.permalink()

            return {
                "success": True,
                "issue_key": new_issue.key,
                "issue_id": new_issue.id,
                "url": jira_url,
            }
        except JiraFailure:
            raise
        except JIRAError as exc:
            status = exc.status_code or 502
            if status == 429:
                headers = exc.response.headers if exc.response is not None else {}
                raise JiraFailure(
                    "jira_rate_limited",
                    "Jira rate limit reached",
                    429,
                    wait_seconds(headers.get("Retry-After")),
                ) from exc
            raise JiraFailure(
                "jira_validation" if status < 500 else "jira_upstream",
                "Jira create failed",
                status if status in (400, 403, 404, 409, 422) else 502,
                uncertain=status >= 500 or status == 408,
            ) from exc
        except Exception as exc:
            raise JiraFailure(
                "jira_unknown", "Jira creation outcome unknown", uncertain=True
            ) from exc

    def get_current_user(self):
        """Get current user information using JIRA API"""
        try:
            if not self.jira:
                raise JiraFailure("jira_unavailable", "Jira unavailable", 503)

            rest = getattr(self, "rest", None)
            user = (
                rest.request("GET", rest.platform + "/myself")
                if rest
                else self.jira.myself()
            )
            return {
                "success": True,
                "user": {
                    key: user.get(key)
                    for key in (
                        "accountId",
                        "name",
                        "displayName",
                        "emailAddress",
                        "active",
                        "timeZone",
                        "locale",
                    )
                },
            }
        except JIRA_CLIENT_ERRORS as e:
            logger.warning("Failed to get current user (%s)", type(e).__name__)
            return {"success": False, "error": "Jira service unavailable"}

    def get_user_projects(self):
        """Get projects accessible by the current user"""
        try:
            if not self.jira:
                raise JiraFailure("jira_unavailable", "Jira unavailable", 503)

            # Get all accessible projects for the user
            if getattr(self, "rest", None):
                return {
                    "success": True,
                    "projects": [
                        {
                            key: row.get(key)
                            for key in (
                                "key",
                                "name",
                                "id",
                                "projectTypeKey",
                                "simplified",
                                "style",
                            )
                        }
                        for row in self.rest.projects()
                    ],
                }
            projects = self.jira.projects()

            return {
                "success": True,
                "projects": [
                    {
                        "key": project.key,
                        "name": project.name,
                        "id": project.id,
                        "projectTypeKey": getattr(project, "projectTypeKey", None),
                        "simplified": getattr(project, "simplified", None),
                        "style": getattr(project, "style", None),
                    }
                    for project in projects
                ],
            }
        except JIRA_CLIENT_ERRORS as e:
            logger.warning("Failed to get user projects (%s)", type(e).__name__)
            return {"success": False, "error": "Jira service unavailable"}

    def get_user_groups(self):
        """Get groups that the current user belongs to"""
        try:
            if not self.jira:
                raise JiraFailure("jira_unavailable", "Jira unavailable", 503)

            if getattr(self, "rest", None):
                user = self.rest.request(
                    "GET", self.rest.platform + "/myself", params={"expand": "groups"}
                )
                return {
                    "success": True,
                    "groups": user.get("groups", {}).get("items", []),
                }
            user = self.jira.myself()
            identity = user.get("accountId") or user["name"]
            groups = (
                self.jira.user(identity, expand="groups")
                .raw.get("groups", {})
                .get("items", [])
            )
            return {
                "success": True,
                "groups": [
                    {"name": group["name"], "groupId": group.get("groupId")}
                    for group in groups
                ],
            }
        except JIRA_CLIENT_ERRORS as e:
            logger.warning("Failed to get user groups (%s)", type(e).__name__)
            return {"success": False, "error": "Jira service unavailable"}

    def get_user_permissions(self, project_key=None):
        """Get permissions for the current user, optionally for a specific project"""
        try:
            if not self.jira:
                raise JiraFailure("jira_unavailable", "Jira unavailable", 503)

            if getattr(self, "rest", None):
                permissions = self.rest.request(
                    "GET",
                    self.rest.platform + "/mypermissions",
                    params={
                        "projectKey": project_key,
                        "permissions": "BROWSE_PROJECTS,CREATE_ISSUES,TRANSITION_ISSUES",
                    },
                )
            else:
                permissions = self.jira.my_permissions(projectKey=project_key)

            return {"success": True, "permissions": permissions["permissions"]}
        except JIRA_CLIENT_ERRORS as e:
            logger.warning("Failed to get user permissions (%s)", type(e).__name__)
            return {"success": False, "error": "Jira service unavailable"}

    def get_issue(self, issue_key):
        """Get JIRA issue details"""
        try:
            if not self.jira:
                raise JiraFailure("jira_unavailable", "Jira unavailable", 503)

            if self.rest:
                data = self.rest.request(
                    "GET",
                    self.rest.platform + "/issue/" + quote(str(issue_key), safe=""),
                    params={
                        "fields": "summary,description,status,created,updated,assignee,priority"
                    },
                )
                fields = data["fields"]
                return {
                    "success": True,
                    "key": data["key"],
                    "summary": fields["summary"],
                    "description": fields.get("description"),
                    "status": fields["status"]["name"],
                    "created": fields["created"],
                    "updated": fields["updated"],
                    "assignee": (fields.get("assignee") or {}).get("displayName"),
                    "priority": (fields.get("priority") or {}).get("name"),
                }
            issue = self.jira.issue(issue_key)
            return {
                "success": True,
                "key": issue.key,
                "summary": issue.fields.summary,
                "description": issue.fields.description,
                "status": issue.fields.status.name,
                "created": issue.fields.created,
                "updated": issue.fields.updated,
                "assignee": issue.fields.assignee.displayName
                if issue.fields.assignee
                else None,
                "priority": issue.fields.priority.name
                if issue.fields.priority
                else None,
            }
        except JIRA_CLIENT_ERRORS as e:
            logger.warning("Failed to get JIRA issue (%s)", type(e).__name__)
            return {"success": False, "error": "Jira service unavailable"}

    def search_team_issues(self, project_key, jql_extra=""):
        """Search for team's JIRA issues"""
        try:
            if not self.jira:
                raise JiraFailure("jira_unavailable", "Jira unavailable", 503)

            jql = f"project = {quoted(project_key)} {jql_extra}".strip()
            if self.rest:
                return {
                    "success": True,
                    "issues": [
                        ticket for page in self.rest.issue_pages(jql) for ticket in page
                    ],
                }
            issues = self.jira.search_issues(jql, maxResults=False)

            return {
                "success": True,
                "issues": [
                    {
                        "key": issue.key,
                        "id": str(issue.id),
                        "updated": issue.fields.updated,
                        "category": issue.fields.status.statusCategory.key,
                        "labels": getattr(issue.fields, "labels", []),
                        "url": issue.permalink(),
                        "summary": issue.fields.summary,
                        "status": issue.fields.status.name,
                        "created": issue.fields.created,
                        "priority": issue.fields.priority.name
                        if issue.fields.priority
                        else None,
                    }
                    for issue in issues
                ],
            }
        except JIRA_CLIENT_ERRORS as e:
            logger.warning("Failed to search JIRA issues (%s)", type(e).__name__)
            return {"success": False, "error": "Jira service unavailable"}
