from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from flask import Blueprint, abort, jsonify, render_template, request
from ..logger_manager import LoggerManager
from ..roster_service import bounded_int, parse_date

log_viewer = Blueprint("log_viewer", __name__)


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


def lines(paths, limit, first=None, last=None, keyword="", severities=()):
    selected = []
    for path in reversed(paths):
        if not path.is_file():
            continue
        for line in newest_lines(path):
            if first and not first <= line[:10] <= last:
                continue
            if keyword.casefold() not in line.casefold():
                continue
            if severities and not any(f" - {level} - " in line for level in severities):
                continue
            selected.append(line)
            if len(selected) == limit:
                return selected[::-1]
    return selected[::-1]


@log_viewer.get("/logs")
def view_logs():
    return render_template("log_viewer.html")


@log_viewer.get("/api/logs/initial")
@log_viewer.get("/api/logs/today")
def recent():
    today = date.today().isoformat() if request.path.endswith("/today") else None
    limit = bounded_int(request.args.get("lineCount", 1000), 10000)
    return jsonify(logs=lines([Path(LoggerManager().log_file)], limit, today, today))


@log_viewer.get("/api/logs/search")
def search_logs():
    today = date.today()
    first = parse_date(
        request.args.get("start_date") or (today - timedelta(days=7)).isoformat()
    )
    last = parse_date(request.args.get("end_date") or today.isoformat())
    if not 0 <= (last - first).days <= 366:
        abort(400, "Invalid log date range")
    active = Path(LoggerManager().log_file)
    paths = sorted(active.parent.glob(active.name + ".????-??-??")) + [active]
    result = defaultdict(list)
    for line in lines(
        paths,
        bounded_int(request.args.get("lineCount", 1000), 10000),
        first.isoformat(),
        last.isoformat(),
        request.args.get("keyword", ""),
        list(filter(None, request.args.get("severities", "").split(","))),
    ):
        result[line[:10]].append(line)
    return jsonify(success=True, results=result)
