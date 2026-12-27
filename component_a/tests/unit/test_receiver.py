"""Signed access context and the size-limited read."""
import io

import pytest

from app.ingestion.receiver import read_limited, sign_context, verify_context
from app.schemas.errors import ErrorCode, IngestionError
from tests.fixtures.synthetic import ACCESS, SOURCE_ID, SOURCE_REF

KEY = b"unit-test-key"
SIG = sign_context(KEY, "acme", SOURCE_ID, SOURCE_REF, ACCESS)


def code_of(fn, *args):
    with pytest.raises(IngestionError) as e:
        fn(*args)
    return e.value.code


def test_signed_context_is_accepted():
    verify_context(KEY, "acme", SOURCE_ID, SOURCE_REF, dict(ACCESS), SIG)


def test_key_order_does_not_matter():
    reordered = dict(reversed(list(ACCESS.items())))
    verify_context(KEY, "acme", SOURCE_ID, SOURCE_REF, reordered, SIG)


@pytest.mark.parametrize("tenant,access", [(None, ACCESS), ("", ACCESS), ("acme", None),
                                           ("acme", {})])
def test_missing_tenant_or_context(tenant, access):
    assert code_of(verify_context, KEY, tenant, SOURCE_ID, SOURCE_REF, access, SIG) \
        is ErrorCode.MISSING_ACCESS_CONTEXT


def test_added_group_is_rejected():
    widened = dict(ACCESS, allowed_groups=["all-employees", "executives"])
    assert code_of(verify_context, KEY, "acme", SOURCE_ID, SOURCE_REF, widened, SIG) \
        is ErrorCode.UNVERIFIED_ACCESS_CONTEXT


def test_changed_tenant_is_rejected():
    assert code_of(verify_context, KEY, "globex", SOURCE_ID, SOURCE_REF, ACCESS, SIG) \
        is ErrorCode.UNVERIFIED_ACCESS_CONTEXT


def test_signature_for_another_document_is_rejected():
    assert code_of(verify_context, KEY, "acme", SOURCE_ID, "hr-portal://documents/9999", ACCESS, SIG) \
        is ErrorCode.UNVERIFIED_ACCESS_CONTEXT


@pytest.mark.parametrize("signature", [None, "", "0" * 64])
def test_missing_or_forged_signature(signature):
    assert code_of(verify_context, KEY, "acme", SOURCE_ID, SOURCE_REF, ACCESS, signature) \
        is ErrorCode.UNVERIFIED_ACCESS_CONTEXT


def test_wrong_key_is_rejected():
    assert code_of(verify_context, b"another-key", "acme", SOURCE_ID, SOURCE_REF, ACCESS, SIG) \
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


# --- v1.2: tenant and group format (decisions OD-01 and OD-02) ------------------------------
from app.ingestion.receiver import check_access  # noqa: E402


@pytest.mark.parametrize("tenant,expected", [("acme", "acme"), ("ACME", "acme"), (" Acme ", "acme"),
                                             ("acme-hr_2", "acme-hr_2")])
def test_tenant_ids_become_lowercase(tenant, expected):
    assert check_access(tenant, ACCESS, "bare", "lower") == expected


def test_exact_tenant_case_can_be_kept():
    assert check_access("ACME", ACCESS, "bare", "exact") == "ACME"


@pytest.mark.parametrize("tenant", ["acme corp", "acme/hr", "", "-acme"])
def test_tenant_ids_in_another_format_are_rejected(tenant):
    with pytest.raises(IngestionError) as err:
        check_access(tenant or " ", ACCESS, "bare", "lower")
    assert err.value.code is ErrorCode.UNVERIFIED_ACCESS_CONTEXT


@pytest.mark.parametrize("groups", [None, [], "all-employees"])
def test_a_missing_or_empty_group_list_is_rejected(groups):
    context = {**ACCESS, "allowed_groups": groups} if groups is not None else {"visibility": "internal"}
    with pytest.raises(IngestionError) as err:
        check_access("acme", context, "bare", "lower")
    assert err.value.code is ErrorCode.MISSING_ACCESS_CONTEXT


@pytest.mark.parametrize("fmt,groups", [
    ("bare", ["group:hr"]), ("bare", ["user:alice"]), ("bare", [" hr"]), ("bare", ["hr team"]), ("bare", [""]),
    ("bare", [3]), ("canonical", ["hr"]), ("canonical", ["user:alice"]), ("canonical", ["role:admin"]),
    ("canonical", ["group: hr"]),
])
def test_groups_in_the_wrong_format_are_rejected(fmt, groups):
    with pytest.raises(IngestionError) as err:
        check_access("acme", {**ACCESS, "allowed_groups": groups}, fmt, "lower")
    assert err.value.code is ErrorCode.UNVERIFIED_ACCESS_CONTEXT


@pytest.mark.parametrize("fmt,groups", [("bare", ["all-employees", "hr"]),
                                        ("canonical", ["group:all-employees", "group:hr"])])
def test_groups_in_the_agreed_format_are_accepted(fmt, groups):
    assert check_access("acme", {**ACCESS, "allowed_groups": groups}, fmt, "lower") == "acme"
