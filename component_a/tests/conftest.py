import pytest

from app.ingestion.version_tracker import VersionTracker


@pytest.fixture
def tracker():
    """A fresh in-memory tracker for each test, so tests never share state."""
    t = VersionTracker(":memory:")
    yield t
    t.close()
