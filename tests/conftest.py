import json
import os

import pytest

from c_retrieval import Budget, Identity, MockKB, RetrievalRequest, load_chunks

ROOT = os.path.join(os.path.dirname(__file__), "..", "mocks")


@pytest.fixture
def chunks():
    return load_chunks(os.path.join(ROOT, "mock_kb.json"))


@pytest.fixture
def kb(chunks):
    return MockKB(chunks)


@pytest.fixture
def users():
    raw = json.load(open(os.path.join(ROOT, "identities.json")))
    return {k: Identity(v["user_id"], v["tenant_id"], frozenset(v["subjects"])) for k, v in raw.items()}


@pytest.fixture
def make_request(users):
    def _make(query, user="alice", deadline_ms=1500, max_chunks=30, refinement=None, identity="use-user"):
        ident = users[user] if identity == "use-user" else identity
        return RetrievalRequest("req-1", "trace-1", query, ident, Budget(deadline_ms, max_chunks), refinement)
    return _make
