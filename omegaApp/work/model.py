"""Shared boundary for work orders and their direct tasks."""

from dataclasses import dataclass


class WorkError(ValueError):
    """Safe, operator-facing contract or reconciliation error."""


@dataclass(frozen=True)
class Task:
    ref: str  # immutable provider ID
    key: str  # display key
    title: str
    status: str  # open / in_progress / done
    serial: str  # optional inventory serial, empty if not available
    assignee: str  # native provider user ID, empty if unassigned
    parent: str  # native parent ID, empty for a root order
    token: str  # cross-provider correlation marker, empty on unlinked items
    revision: str  # version or timestamp
