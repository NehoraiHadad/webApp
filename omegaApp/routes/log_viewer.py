import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from heapq import merge
from pathlib import Path

from flask import Blueprint, abort, jsonify, render_template, request

from ..logger_manager import LoggerManager

log_viewer = Blueprint("log_viewer", __name__)
LOG_HEADER = re.compile(
    r"^(\d{4}-\d{2}-\d{2})(?:[ T]([\d:,.]+))? - [^\n]+? - ([A-Z]+) - "
)


def newest_lines(path, block_size=65536):
    with path.open("rb") as stream:
        position = stream.seek(0, 2)
        remainder = b""
        while position:
            size = min(position, block_size)
            position -= size
            stream.seek(position)
            chunk = stream.read(size) + remainder
            parts = chunk.split(b"\n")
            remainder = parts.pop(0)
            for raw in reversed(parts):
                if raw:
                    yield raw.decode("utf-8", "replace") + "\n"
        if remainder:
            yield remainder.decode("utf-8", "replace") + "\n"


def newest_events(path, first, last, keyword, severities):
    trailing = []
    try:
        for line in newest_lines(path):
            header = LOG_HEADER.match(line)
            if not header:
                trailing.append(line)
                continue
            day, time, level = header.groups()
            event = line + "".join(reversed(trailing))
            trailing.clear()
            if first and day < first:
                return
            if (
                (not last or day <= last)
                and (not severities or level in severities)
                and keyword in event.casefold()
            ):
                yield (day, time or ""), event
    except FileNotFoundError:
        # A rotation can remove a path between discovery and reading.
        return


def log_paths(archived):
    active = Path(LoggerManager().log_file)
    files = [active, *active.parent.glob(f"{active.stem}.[0-9]*{active.suffix}")]
    if archived:
        files += list(active.parent.glob(f"{active.name}.????-??-??"))
        files += list(
            active.parent.glob(f"{active.stem}.[0-9]*{active.suffix}.????-??-??")
        )
    return {path for path in files if path.is_file()}


def lines(paths, limit, first=None, last=None, keyword="", severities=()):
    selected = []
    sources = [
        newest_events(path, first, last, keyword.casefold(), severities)
        for path in paths
    ]
    try:
        for _, event in merge(*sources, key=lambda item: item[0], reverse=True):
            selected.append(event)
            if len(selected) == limit:
                break
    finally:
        for source in sources:
            source.close()
    return selected[::-1]


def line_limit():
    limit = request.args.get("lineCount", 1000, type=int)
    if not 1 <= limit <= 10000 or (
        "lineCount" in request.args and str(limit) != request.args["lineCount"]
    ):
        abort(400, "יש להזין מגבלה בין 1 ל־10000")
    return limit


def date_value(value):
    try:
        day = datetime.strptime(value, "%Y-%m-%d").date()
        if day.isoformat() == value:
            return day
    except ValueError:
        pass
    abort(400, "תאריך צריך להיות בתבנית YYYY-MM-DD")


def utc_day():
    return datetime.now(UTC).date()


@log_viewer.get("/logs")
def view_logs():
    today = utc_day()
    return render_template(
        "log_viewer.html",
        log_today=today.isoformat(),
        log_start=(today - timedelta(days=7)).isoformat(),
    )


@log_viewer.get("/api/logs/initial")
@log_viewer.get("/api/logs/today", endpoint="today_logs")
def recent():
    today = utc_day().isoformat() if request.path.endswith("/today") else None
    return jsonify(logs=lines(log_paths(archived=False), line_limit(), today, today))


@log_viewer.get("/api/logs/search")
def search_logs():
    today = utc_day()
    first = date_value(
        request.args.get("start_date") or (today - timedelta(days=7)).isoformat()
    )
    last = date_value(request.args.get("end_date") or today.isoformat())
    if not 0 <= (last - first).days <= 366:
        abort(400, "טווח תאריכים לא תקין")
    result = defaultdict(list)
    for event in lines(
        log_paths(archived=True),
        line_limit(),
        first.isoformat(),
        last.isoformat(),
        request.args.get("keyword", ""),
        set(filter(None, request.args.get("severities", "").split(","))),
    ):
        result[event[:10]].append(event)
    return jsonify(success=True, results=result)
