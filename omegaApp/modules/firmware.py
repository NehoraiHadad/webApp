"""Shared firmware approval and execution boundaries for UCS and iDRAC."""

import hashlib
import json
import time


class ReviewRequired(ValueError):
    """Hardware facts or local compatibility policy need operator review."""

    def __init__(self, message, observations=None):
        super().__init__(message)
        self.observations = observations


class StopRequested(Exception):
    """No further hardware changes should be submitted."""


class RecoveryRequired(Exception):
    """An operator must reconcile hardware state before another job can run."""


def provider_for(automation_type):
    return "dell" if automation_type == "dell_upgrade" else "ucs"


def fingerprint(plan):
    encoded = json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def approval_fingerprint(job_id, plan, expires):
    return fingerprint({"plan": plan, "job": job_id, "expires": expires})


def validate_approval(job, plan):
    """Bind each dispatch to a fresh observation of the approved hardware plan."""
    expires = job["plan_expires_at"]
    if not job["approved_by"] or not expires or expires <= time.time():
        raise ReviewRequired("A fresh approved plan is required")
    observed = approval_fingerprint(job["instance_id"], plan, expires)
    if observed != job["plan_fingerprint"] or plan != json.loads(job["plan_json"]):
        raise ReviewRequired("Inventory or approved compatibility path has changed")
