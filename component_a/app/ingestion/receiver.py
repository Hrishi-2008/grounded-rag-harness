"""Stage 01, first half: check who is asking, then read the bytes within the size limit.

The access context is verified before a single byte of the file is read: first the signature, then its
shape. Fail closed: a missing or empty group list, a blank or padded group name, or a name in the wrong
format stops the job, so B never receives a document nobody (or the wrong principal) can read.
"""
import hashlib
import hmac
import json
import re
from typing import BinaryIO

from app.schemas.errors import ErrorCode, IngestionError

CHUNK_BYTES = 1024 * 1024


def _context_payload(tenant_id: str, source_id: str, source_ref: str, access_context: dict) -> bytes:
    """The exact bytes that are signed: sorted keys and no spaces, so both sides build the same text."""
    return json.dumps(
        {"tenant_id": tenant_id, "source_id": source_id, "source_ref": source_ref,
         "access_context": access_context},
        sort_keys=True, separators=(",", ":"),
    ).encode()


def sign_context(key: bytes, tenant_id: str, source_id: str, source_ref: str, access_context: dict) -> str:
    """Runs in the trusted upstream service, after it has authenticated the uploader.

    It is here so tests and demos can produce valid requests; Component A itself only verifies.
    """
    payload = _context_payload(tenant_id, source_id, source_ref, access_context)
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def verify_context(key: bytes, tenant_id: str | None, source_id: str, source_ref: str,
                   access_context: dict | None, signature: str | None) -> None:
    """Accepts only the context the trusted service signed. Any edit by the uploader breaks the match."""
    if not tenant_id or not access_context:
        raise IngestionError(ErrorCode.MISSING_ACCESS_CONTEXT)
    expected = sign_context(key, tenant_id, source_id, source_ref, access_context)
    if not signature or not hmac.compare_digest(signature, expected):   # constant-time comparison
        raise IngestionError(ErrorCode.UNVERIFIED_ACCESS_CONTEXT)


TENANT_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")              # after lowercasing
BARE_GROUP = re.compile(r"^(?!(?:group|user|role):)[^\s:][^\s]*$")        # "all-employees"
CANONICAL_GROUP = re.compile(r"^group:\S(.*\S)?$")                       # "group:all-employees"


def check_access(tenant_id: str, access_context: dict, principal_format: str, tenant_id_case: str) -> str:
    """Checks a signed context's shape and returns the tenant ID to use from here on.

    principal_format "bare": every allowed group is a plain name and B adds "group:" once.
    principal_format "canonical": every allowed group is already "group:<name>".
    user: and role: principals never belong in allowed_groups. Raises IngestionError, never with values.
    """
    tenant = tenant_id.strip().lower() if tenant_id_case == "lower" else tenant_id
    if tenant_id_case == "lower" and not TENANT_PATTERN.match(tenant):
        raise IngestionError(ErrorCode.UNVERIFIED_ACCESS_CONTEXT)
    groups = access_context.get("allowed_groups")
    if not isinstance(groups, list) or not groups:
        raise IngestionError(ErrorCode.MISSING_ACCESS_CONTEXT)
    pattern = CANONICAL_GROUP if principal_format == "canonical" else BARE_GROUP
    if not all(isinstance(g, str) and pattern.match(g) for g in groups):
        raise IngestionError(ErrorCode.UNVERIFIED_ACCESS_CONTEXT)
    return tenant


def read_limited(file: bytes | BinaryIO, max_bytes: int) -> bytes:
    """Reads the upload, stopping as soon as it passes max_bytes, so a huge file is never fully loaded."""
    if isinstance(file, (bytes, bytearray)):
        data = bytes(file)
        if len(data) > max_bytes:
            raise IngestionError(ErrorCode.FILE_TOO_LARGE)
    else:
        chunks, total = [], 0
        while chunk := file.read(CHUNK_BYTES):
            total += len(chunk)
            if total > max_bytes:
                raise IngestionError(ErrorCode.FILE_TOO_LARGE)
            chunks.append(chunk)
        data = b"".join(chunks)
    if not data:
        raise IngestionError(ErrorCode.EMPTY_FILE)
    return data
