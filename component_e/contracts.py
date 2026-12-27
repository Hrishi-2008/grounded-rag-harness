from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

# Canonical principal format aligned with Component B (SC-06 / OD-01).
PRINCIPAL_PATTERN = re.compile(r"^(group|user|role):\S(.*\S)?$")


class HarnessError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def require_text(*values: str) -> None:
    if any(not isinstance(v, str) or not v.strip() for v in values):
        raise HarnessError("INVALID_INPUT")


def is_canonical_principal(value: str) -> bool:
    return isinstance(value, str) and PRINCIPAL_PATTERN.fullmatch(value) is not None


def require_canonical_principals(subjects: frozenset[str]) -> frozenset[str]:
    if (
        not isinstance(subjects, frozenset)
        or not subjects
        or any(not is_canonical_principal(s) for s in subjects)
    ):
        raise HarnessError("INVALID_PRINCIPAL")
    return subjects


@dataclass(frozen=True)
class Config:
    database: Path
    timeout_ms: int = 30000
    tenant_limit: int = 64
    global_limit: int = 512
    user_limit: int = 64

    def __post_init__(self) -> None:
        if any(
            type(n) is not int or n < 1
            for n in (self.tenant_limit, self.global_limit, self.user_limit)
        ):
            raise HarnessError("INVALID_QUOTA")
        if type(self.timeout_ms) is not int or not 0 < self.timeout_ms <= 2**62:
            raise HarnessError("INVALID_TIMEOUT")


@dataclass(frozen=True)
class Identity:
    user_id: str
    tenant_id: str
    subjects: frozenset[str]

    def __post_init__(self) -> None:
        if not isinstance(self.subjects, frozenset) or not self.subjects:
            raise HarnessError("INVALID_IDENTITY")
        require_text(self.user_id, self.tenant_id, *self.subjects)


@dataclass(frozen=True)
class Request:
    key: str
    query: str
    expires_ms: int | None = None

    def __post_init__(self) -> None:
        require_text(self.key, self.query)
        if len(self.key) > 256 or len(self.query) > 2000:
            raise HarnessError("REQUEST_TOO_LARGE")
        if self.expires_ms is not None and type(self.expires_ms) is not int:
            raise HarnessError("INVALID_EXPIRY")


if TYPE_CHECKING:
    from .controls import Controls


class Stage(StrEnum):
    REFINING = "REFINING"
    CORRECTING = "CORRECTING"
    ADMITTED = "ADMITTED"
    RETRIEVING = "RETRIEVING"
    ASSESSING = "ASSESSING"
    EVIDENCE_READY = "EVIDENCE_READY"
    ROUTING = "ROUTING"
    GENERATING = "GENERATING"
    VERIFYING = "VERIFYING"
    OUTPUT_CHECK = "OUTPUT_CHECK"
    COMMITTING = "COMMITTING"
    TERMINAL = "TERMINAL"
    FINALIZING = "FINALIZING"


class Outcome(StrEnum):
    PARTIAL = "partial"
    VERIFIED = "verified"
    ABSTAINED = "abstained"
    FAILED = "failed"
    CANCELLED = "cancelled"
    CLARIFICATION_REQUIRED = "clarification_required"


@dataclass(frozen=True)
class Run:
    run_id: str
    trace_id: str
    deadline_ms: int
    stage: Stage = Stage.ADMITTED
    version: int = 0
    outcome: Outcome | None = None


@dataclass(frozen=True)
class Context:
    identity: Identity
    request: Request
    run: Run
    controls: Controls | None = None
    attempt: int = 1
    seen: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
