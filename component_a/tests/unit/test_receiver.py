"""Signed access context and the size-limited read."""
import io

import pytest

from app.ingestion.receiver import read_limited, sign_context, verify_context
from app.schemas.errors import ErrorCode, IngestionError
from tests.fixtures.synthetic import ACCESS, SOURCE_ID, SOURCE_REF

KEY = b"unit-test-key"
SIG = sign_context(KEY, "TENANT_ACME", SOURCE_ID, SOURCE_REF, ACCESS)


def code_of(fn, *args):
    with pytest.raises(IngestionError) as e:
        fn(*args)
    return e.value.code


def test_signed_context_is_accepted():
    verify_context(KEY, "TENANT_ACME", SOURCE_ID, SOURCE_REF, dict(ACCESS), SIG)


def test_key_order_does_not_matter():
    reordered = dict(reversed(list(ACCESS.items())))
    verify_context(KEY, "TENANT_ACME", SOURCE_ID, SOURCE_REF, reordered, SIG)


@pytest.mark.parametrize("tenant,access", [(None, ACCESS), ("", ACCESS), ("TENANT_ACME", None),
                                           ("TENANT_ACME", {})])
def test_missing_tenant_or_context(tenant, access):
    assert code_of(verify_context, KEY, tenant, SOURCE_ID, SOURCE_REF, access, SIG) \
        is ErrorCode.MISSING_ACCESS_CONTEXT


def test_added_group_is_rejected():
    widened = dict(ACCESS, allowed_groups=["all-employees", "executives"])
    assert code_of(verify_context, KEY, "TENANT_ACME", SOURCE_ID, SOURCE_REF, widened, SIG) \
        is ErrorCode.UNVERIFIED_ACCESS_CONTEXT


def test_changed_tenant_is_rejected():
    assert code_of(verify_context, KEY, "TENANT_GLOBEX", SOURCE_ID, SOURCE_REF, ACCESS, SIG) \
        is ErrorCode.UNVERIFIED_ACCESS_CONTEXT


def test_signature_for_another_document_is_rejected():
    assert code_of(verify_context, KEY, "TENANT_ACME", SOURCE_ID, "hr-portal://documents/9999", ACCESS, SIG) \
        is ErrorCode.UNVERIFIED_ACCESS_CONTEXT


@pytest.mark.parametrize("signature", [None, "", "0" * 64])
def test_missing_or_forged_signature(signature):
    assert code_of(verify_context, KEY, "TENANT_ACME", SOURCE_ID, SOURCE_REF, ACCESS, signature) \
        is ErrorCode.UNVERIFIED_ACCESS_CONTEXT


def test_wrong_key_is_rejected():
    assert code_of(verify_context, b"another-key", "TENANT_ACME", SOURCE_ID, SOURCE_REF, ACCESS, SIG) \
        is ErrorCode.UNVERIFIED_ACCESS_CONTEXT


def test_read_within_limit():
    assert read_limited(b"abc", 3) == b"abc"
    assert read_limited(io.BytesIO(b"abc"), 3) == b"abc"


def test_empty_file():
    assert code_of(read_limited, b"", 10) is ErrorCode.EMPTY_FILE
    assert code_of(read_limited, io.BytesIO(b""), 10) is ErrorCode.EMPTY_FILE


class CountingStream(io.RawIOBase):
    """An endless stream that counts how many bytes were taken from it."""
    def __init__(self):
        self.taken = 0

    def read(self, n=-1):
        self.taken += n
        return b"x" * n


def test_oversized_stream_stops_early():
    stream = CountingStream()
    assert code_of(read_limited, stream, 3 * 1024 * 1024) is ErrorCode.FILE_TOO_LARGE
    assert stream.taken <= 4 * 1024 * 1024          # stopped one chunk past the limit, not at the end
