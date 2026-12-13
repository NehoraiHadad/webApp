"""Run a read-only inventory, one reconciliation, or a scheduled work service."""

import getpass
import time

import click
from filelock import Timeout
from flask import current_app
from flask.cli import with_appcontext

from ..db import get_db
from ..worker_status import heartbeat
from .engine import connections, lock, synchronize
from .model import WorkError
from .routes import work
from .store import change, get, request_sync


@work.cli.command("check")
@with_appcontext
def check():
    """Read both scopes without changing work records or queue state."""
    try:
        with connections() as (adapters, directory):
            for name, adapter in adapters.items():
                tasks = adapter.scan()
                unknown = 0
                for task in tasks:
                    try:
                        directory.normalize(name, task)
                    except WorkError:
                        unknown += 1
                click.echo(
                    f"{name}: {len(tasks)} records, {sum(bool(t.parent) for t in tasks)} subtasks, {unknown} unmapped assignees"
                )
    except Exception as exc:
        raise click.ClickException(
            str(exc) if isinstance(exc, WorkError) else type(exc).__name__
        ) from exc


@work.cli.command("worker")
@click.option("--watch", is_flag=True)
@click.option(
    "--interval", type=click.IntRange(30, 86400), default=300, show_default=True
)
@with_appcontext
def worker(watch, interval):
    """Poll the two dedicated work scopes. Manual requests wake a polling service."""
    if not current_app.config["WORK_SYNC_ENABLED"]:
        raise click.ClickException("WORK_SYNC_ENABLED is disabled")
    while True:
        heartbeat("work")
        try:
            result = synchronize()
            click.echo(result)
        except Exception as exc:
            msg = str(exc) if isinstance(exc, WorkError) else type(exc).__name__
            if not watch:
                raise click.ClickException(msg) from exc
            current_app.logger.warning("Work synchronization failed: %s", msg)
        if not watch:
            return
        deadline = time.monotonic() + interval
        while time.monotonic() < deadline:
            time.sleep(5)
            heartbeat("work")
            if get_db().execute("SELECT requested FROM work_control").fetchone()[0]:
                break


@work.cli.command("release")
@click.argument("item_id", type=int)
@click.option("--revision", type=int, required=True)
@click.option("--verified-not-applied", is_flag=True, required=True)
@click.option("--note", required=True)
@with_appcontext
def release(item_id, revision, verified_not_applied, note):
    """Allow a new attempt only after independent inspection of the destination."""
    try:
        with lock(), get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = get(db, item_id)
            if (
                not verified_not_applied
                or not 5 <= len(note.strip()) <= 300
                or not row
                or row["revision"] != revision
                or not row["intent"]
                or row["state"] != "uncertain"
            ):
                raise click.ClickException(
                    "Check the revision, pending write and verification note"
                )
            actor = getpass.getuser()
            change(
                db,
                item_id,
                actor=actor,
                intent=None,
                state="pending",
                message="לאחר בדיקה ידנית · " + note.strip(),
            )
            request_sync(db, actor)
    except Timeout as exc:
        raise click.ClickException("Work sync busy") from exc


@work.cli.command("pair")
@click.argument("jira_id")
@click.argument("dcim_id")
@click.option("--confirm", is_flag=True, required=True)
@with_appcontext
def pair_existing(jira_id, dcim_id, confirm):
    """Explicitly associate existing records by native ID, without remote writes."""
    from .engine import scope
    from .pairing import pair

    try:
        with lock(), connections() as (adapters, _):
            site = scope(current_app.config)
            jira = adapters["jira"].read(jira_id)
            dcim = adapters["dcim"].read(dcim_id)
            with get_db() as db:
                db.execute("BEGIN IMMEDIATE")
                if not confirm or db.execute(
                    "SELECT site FROM work_control"
                ).fetchone()[0] not in (None, site):
                    raise WorkError("יעד הסנכרון השתנה")
                db.execute("UPDATE work_control SET site=?", (site,))
                key = pair(db, jira, dcim, getpass.getuser())
                request_sync(db, getpass.getuser())
        click.echo(f"Linked work item {key}")
    except Exception as exc:
        raise click.ClickException(
            str(exc) if isinstance(exc, WorkError) else type(exc).__name__
        ) from exc


@work.cli.command("inspect-ita")
@click.argument("spec", required=False, type=click.Path(exists=True, dir_okay=False))
@with_appcontext
def inspect_ita(spec):
    """List candidate Work Order and Task operations in a local ITA OpenAPI file."""
    import json
    import re
    from pathlib import Path

    from .dcim import DcimOrders

    config = current_app.config
    path = spec or config.get("DCIM_OPENAPI_FILE")
    if not path:
        raise click.ClickException(
            "Specify a local OpenAPI JSON file or DCIM_OPENAPI_FILE"
        )
    try:
        paths = json.loads(Path(path).read_text(encoding="utf-8-sig"))["paths"]
        if not isinstance(paths, dict):
            raise TypeError
    except (OSError, KeyError, ValueError, TypeError) as exc:
        raise click.ClickException("Cannot read local OpenAPI paths") from exc
    count = 0
    for route, ops in sorted(paths.items()):
        if (
            not isinstance(ops, dict)
            or not route.startswith("/")
            or not route.isprintable()
        ):
            continue
        for method in ("get", "post", "patch", "put"):
            operation = ops.get(method)
            if not isinstance(operation, dict):
                continue
            descriptor = " ".join(
                [
                    route,
                    str(operation.get("operationId", "")),
                    str(operation.get("tags", "")),
                ]
            )
            if re.search(
                r"work[ _-]?orders?|(?:^|[/ _-])tasks?\b", descriptor, re.IGNORECASE
            ):
                count += 1
                click.echo(f"{method.upper():5} {route}")
    if not count:
        raise click.ClickException("No candidate Work Order or Task operations found")
    click.echo(
        "Candidates only. Confirm permissions, field mapping and workflow effects on site."
    )
    if config["WORK_DCIM"].get("orders") and not config["WORK_DCIM"].get("property"):
        try:
            DcimOrders({**config, "DCIM_OPENAPI_FILE": path})
        except WorkError as exc:
            raise click.ClickException(str(exc)) from exc
        click.echo("Configured Work Order mapping passed local route checks.")
