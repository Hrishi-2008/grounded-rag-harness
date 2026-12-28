"""M5: document lifecycle (state machine, activate, delete, ACL change, reconcile)."""

from .failures import FailedDocument, list_failed, record_failure
from .manager import (
    FLAG_OLDER_THAN_ACTIVE,
    ActivationResult,
    Mismatch,
    activate,
    delete,
    purge_deleted,
    reconcile,
    update_acl,
)
from .states import ALLOWED, can_transition, check_transition

__all__ = [
    "ALLOWED",
    "FLAG_OLDER_THAN_ACTIVE",
    "ActivationResult",
    "FailedDocument",
    "Mismatch",
    "activate",
    "can_transition",
    "check_transition",
    "delete",
    "list_failed",
    "purge_deleted",
    "reconcile",
    "record_failure",
    "update_acl",
]
