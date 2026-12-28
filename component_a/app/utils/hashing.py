"""The content fingerprint: SHA-256 over the original bytes, before any change."""
import hashlib


def content_hash(data: bytes) -> str:
    """Identical bytes always give the same value, written as sha256:<64 hex characters>."""
    return "sha256:" + hashlib.sha256(data).hexdigest()
