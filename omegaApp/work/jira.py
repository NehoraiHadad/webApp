"""Jira work orders. Keep project tasks separate from the incident integration."""

import re
from dataclasses import replace

from ..asset_registry import valid_serial
from ..modules.jira_rest import JiraRest, quoted
from ..modules.jira_sync import timestamp
from ..security import require_integration_write
from .model import Task, WorkError

STATUS = {"new": "open", "indeterminate": "in_progress", "done": "done"}
TOKEN = re.compile(r"ow-[0-9a-f]{32}")
MAX_PAGES = 100
MAX_ISSUES = 5000


def _id(value):
    if not re.fullmatch(r"[1-9][0-9]{0,24}", str(value)):
        raise WorkError("מזהה Jira אינו תקין")
    return str(value)


def _text(value):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise WorkError("שדה טקסט ב־Jira חסר או אינו תקין")
    return value.strip()


def _category(status):
    category = status["statusCategory"]["key"]
    if category not in STATUS:
        raise WorkError("קטגוריית המצב ב־Jira אינה מוכרת")
    return STATUS[category]


def _marker(labels):
    if not isinstance(labels, list) or any(not isinstance(v, str) for v in labels):
        raise WorkError("נדרשת גישת קריאה לתוויות ב־Jira")
    markers = [v for v in labels if v.startswith("ow-")]
    if not markers:
        return ""
    if len(markers) != 1 or not TOKEN.fullmatch(markers[0]):
        raise WorkError("תווית הקישור למשימה ב־Jira אינה חד־משמעית")
    return markers[0]


class JiraOrders:
    def __init__(self, config):
        settings = config.get("WORK_JIRA")
        if config.get("JIRA_DEPLOYMENT") not in {
            "cloud",
            "data_center",
        } or not isinstance(settings, dict):
            raise WorkError("יש להגדיר Jira Cloud או Data Center עבור הזמנות עבודה")
        self.project = str(settings.get("project") or "")
        self.project_field = "id" if self.project.isdigit() else "key"
        self.root = _id(settings.get("type"))
        self.child = _id(settings.get("subtask_type"))
        self.serial = settings.get("serial_field", "")
        transitions = settings.get("transitions", {})
        if (
            not re.fullmatch(r"[A-Z][A-Z0-9_]{0,40}|[1-9][0-9]{0,24}", self.project)
            or self.root == self.child
            or not isinstance(self.serial, str)
            or (self.serial and not re.fullmatch(r"customfield_[0-9]+", self.serial))
            or not isinstance(transitions, dict)
            or set(transitions) - set(STATUS.values())
        ):
            raise WorkError("הגדרות WORK_JIRA אינן תקינות")
        self.transitions = {state: _id(v) for state, v in transitions.items()}
        self.fields = "project,issuetype,parent,summary,status,updated,assignee,labels"
        if self.serial:
            self.fields += "," + self.serial
        self.rest = JiraRest(config)
        self.identity = "accountId" if self.rest.cloud else "name"
        self.issue = self.rest.platform + "/issue"

    def before_write(self):
        """The worker replaces this hook to persist its intent before a mutation."""

    def _write(self, method, path, payload):
        self.before_write()
        return self.rest.request(method, path, mutation=True, json=payload)

    def close(self):
        self.rest.session.close()

    def _task(self, item):
        try:
            fields = item["fields"]
            kind = fields["issuetype"]
            issue_type = _id(kind["id"])
            child = issue_type == self.child
            if (
                str(fields["project"][self.project_field]) != self.project
                or issue_type not in {self.root, self.child}
                or kind.get("subtask", child) is not child
            ):
                raise WorkError("המשימה אינה בפרויקט או בסוג המשימות שהוגדרו ב־Jira")
            ref = _id(item["id"])
            key = _text(item["key"])
            if not re.fullmatch(r"[A-Z][A-Z0-9_]*-[1-9][0-9]*", key):
                raise WorkError("מפתח משימת Jira אינו תקין")
            # Cloud can populate parent with an epic on a non-subtask.
            parent = _id(fields["parent"]["id"]) if child else ""
            serial = fields[self.serial] if self.serial else ""
            if serial not in (None, "") and not valid_serial(serial):
                raise WorkError("המספר הסידורי ב־Jira אינו תקין")
            assignee = fields["assignee"]
            revision = timestamp(fields["updated"])
            if not revision or parent == ref:
                raise WorkError("קישור למשימת אב או חותמת זמן ב־Jira אינם תקינים")
            return Task(
                ref=ref,
                key=key,
                title=_text(fields["summary"]),
                status=_category(fields["status"]),
                serial=(serial or "").strip(),
                assignee="" if assignee is None else _text(assignee[self.identity]),
                parent=parent,
                token=_marker(fields["labels"]),
                revision=revision,
            )
        except (KeyError, TypeError, AttributeError) as exc:
            raise WorkError("חסרים שדות בתשובת Jira עבור משימה") from exc

    def _search(self, marker=""):
        jql = f"project = {quoted(self.project)} AND issuetype IN ({self.root}, {self.child})"
        if marker:
            jql += " AND labels = " + quoted(marker)
        params = {
            "fields": self.fields,
            "jql": jql + " ORDER BY key ASC",
            "maxResults": 100,
        }
        path = self.rest.platform + ("/search/jql" if self.rest.cloud else "/search")
        seen_pages = set()
        rows = {}
        total = None
        for _ in range(MAX_PAGES):
            start = len(rows)
            if not self.rest.cloud:
                params["startAt"] = start
            page = self.rest.request("GET", path, params=params)
            items = page.get("issues")
            if not isinstance(items, list) or start + len(items) > MAX_ISSUES:
                raise WorkError("רשימת המשימות מ־Jira חסרה או גדולה מדי")
            for item in items:
                task = self._task(item)
                if task.ref in rows or (marker and task.token != marker):
                    raise WorkError("תוצאות חיפוש המשימות ב־Jira אינן עקביות")
                rows[task.ref] = task
            if self.rest.cloud:
                token = page.get("nextPageToken")
                if not token and page.get("isLast") is True:
                    return list(rows.values())
                if (
                    not isinstance(token, str)
                    or not token
                    or token in seen_pages
                    or page.get("isLast") is True
                ):
                    raise WorkError("אסימון הדפדוף בתוצאות Jira אינו תקין")
                seen_pages.add(token)
                params["nextPageToken"] = token
            else:
                if total is None:
                    total = page.get("total")
                if (
                    type(total) is not int
                    or not len(rows) <= total <= MAX_ISSUES
                    or page.get("startAt") != start
                    or page.get("total") != total
                ):
                    raise WorkError("מספר התוצאות או מיקום הדף ב־Jira אינם תקינים")
                if len(rows) == total:
                    return list(rows.values())
                if not items:
                    raise WorkError("דף תוצאות החיפוש ב־Jira חסר")
        raise WorkError("מספר עמודי התוצאות ב־Jira חורג מהמגבלה")

    def scan(self):
        return self._search()

    def read(self, ref):
        path = self.issue + "/" + _id(ref)
        task = self._task(
            self.rest.request("GET", path, params={"fields": self.fields})
        )
        if task.ref != str(ref):
            raise WorkError("זהות המשימה ב־Jira השתנתה")
        return task

    def _changes(self, desired, before=None):
        fields = {}
        if not before or before.title != desired.title:
            if len(_text(desired.title)) > 255:
                raise WorkError("כותרת המשימה ב־Jira חורגת מ־255 תווים")
            fields["summary"] = desired.title
        if not before or before.assignee != desired.assignee:
            # Cloud create-issue takes the account ID in the user reference's
            # id field. Read responses identify that same account by accountId.
            identity = "id" if self.rest.cloud and before is None else self.identity
            fields["assignee"] = (
                {identity: _text(desired.assignee)} if desired.assignee else None
            )
        if (not before and desired.serial) or (
            before and desired.serial != before.serial
        ):
            if not self.serial or (desired.serial and not valid_serial(desired.serial)):
                raise WorkError("נדרשים מספר סידורי תקין ושדה טקסט מתאים ב־Jira")
            fields[self.serial] = desired.serial or None
        return fields

    def create(self, task):
        require_integration_write("jira")
        if not TOKEN.fullmatch(task.token):
            raise WorkError("נדרשת תווית קישור ייחודית ליצירת המשימה ב־Jira")
        fields = self._changes(task)
        fields.update(
            project={self.project_field: self.project},
            issuetype={"id": self.child if task.parent else self.root},
            labels=[task.token],
        )
        if task.parent:
            parent = self.read(task.parent)
            if parent.parent or (
                task.serial
                and parent.serial
                and task.serial.casefold() != parent.serial.casefold()
            ):
                raise WorkError("משימת האב ב־Jira אינה מתאימה לשרת")
            fields["parent"] = {"id": parent.ref}
        # This guards repeat deliveries visible in search. The outbox must still
        # retain ambiguous POSTs because Jira indexes new issues asynchronously.
        found = self._search(task.token)
        if len(found) > 1:
            raise WorkError("תווית הקישור משויכת לכמה משימות ב־Jira")
        if found:
            result = self.read(found[0].ref)
        else:
            created = self._write("POST", self.issue, {"fields": fields})
            result = self.read(_id(created.get("id")))
        if (
            result.token != task.token
            or result.parent != task.parent
            or result.serial != task.serial
        ):
            raise WorkError("לא ניתן לאמת את זהות המשימה שנוצרה ב־Jira")
        return result

    def _transition(self, ref, status):
        configured = self.transitions.get(status)
        if not configured:
            raise WorkError("יש להגדיר מעבר ב־Jira למצב המבוקש")
        try:
            choices = self.rest.transitions(ref)
            matching = [t for t in choices if str(t["id"]) == configured]
            if len(matching) != 1 or _category(matching[0]["to"]) != status:
                raise WorkError("המעבר שהוגדר ב־Jira אינו זמין למצב המבוקש")
        except (TypeError, KeyError) as exc:
            raise WorkError("חסרים פרטים של מעבר מצב ב־Jira") from exc
        return configured

    def update(self, before, desired):
        require_integration_write("jira")
        if before.parent != desired.parent or desired.ref != before.ref:
            raise WorkError("לא ניתן לשנות את זהות משימת Jira או את משימת האב")
        fields = self._changes(desired, before)
        transition = None
        if desired.status != before.status:
            transition = self._transition(_id(before.ref), desired.status)
        current = self.read(before.ref)
        if current != before:
            raise WorkError("המשימה ב־Jira השתנתה מאז הקריאה האחרונה")
        path = self.issue + "/" + before.ref
        if fields:
            self._write("PUT", path, {"fields": fields})
            current = self._confirm(
                replace(
                    before,
                    title=desired.title,
                    assignee=desired.assignee,
                    serial=desired.serial,
                )
            )
        if transition:
            self._write(
                "POST", path + "/transitions", {"transition": {"id": transition}}
            )
            current = self._confirm(replace(current, status=desired.status))
        return current

    def _confirm(self, expected):
        result = self.read(expected.ref)
        if result != replace(expected, revision=result.revision):
            raise WorkError("לא ניתן לאמת את עדכון המשימה ב־Jira")
        return result
