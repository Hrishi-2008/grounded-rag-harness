"""M5: document lifecycle (state machine, activate, delete, ACL change, reconcile)."""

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
    "Mismatch",
    "activate",
    "can_transition",
    "check_transition",
    "delete",
    "purge_deleted",
    "reconcile",
    "update_acl",
]
