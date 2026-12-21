"""Secrets: tested regular expressions only in v1.0, each masked as [SECRET].

Each rule marks the secret part with a group named "secret", so only that part is replaced:
"password: hunter2" becomes "password: [SECRET]". detect-secrets is deferred until it is evaluated.
"""
import re

SECRET_RULES = [
    r"(?P<secret>-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----)",
    r"\b(?P<secret>AKIA[0-9A-Z]{16})\b",                                    # AWS access key ID
    r"\b(?P<secret>gh[pousr]_[A-Za-z0-9]{36})\b",                           # GitHub token
    r"\b(?P<secret>eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,})",                    # JSON Web Token
    r"://[^\s:/@]+:(?P<secret>(?!\[SECRET\])[^\s@/]+)@",                    # password inside a URL
    r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|token)\s*[:=]\s*(?P<secret>(?!\[SECRET\])\S+)",
]
SECRET_PATTERNS = [re.compile(rule) for rule in SECRET_RULES]


def secret_spans(text: str) -> list[tuple[int, int, str]]:
    """(start, end, "SECRET") for every secret found, possibly overlapping."""
    return [(m.start("secret"), m.end("secret"), "SECRET")
            for pattern in SECRET_PATTERNS for m in pattern.finditer(text)]
