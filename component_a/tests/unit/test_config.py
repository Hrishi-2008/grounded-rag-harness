import pytest
from pydantic import ValidationError

from app.config import Settings


def test_defaults_and_environment(monkeypatch):
    monkeypatch.setenv("COMPONENT_A_CONTEXT_SIGNING_KEY", "super-secret-key-123")
    monkeypatch.setenv("COMPONENT_A_MAX_PAGES", "50")
    cfg = Settings(_env_file=None)
    assert cfg.max_pages == 50
    assert cfg.allow_partial_delivery is False and cfg.dev_mode is True
    assert cfg.spacy_model == "en_core_web_lg" and "ADDRESS" not in cfg.pii_categories
    assert "super-secret-key-123" not in repr(cfg)            # the key never prints


def test_no_signing_key_no_start(monkeypatch):
    monkeypatch.delenv("COMPONENT_A_CONTEXT_SIGNING_KEY", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
