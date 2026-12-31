"""Secrets: tested regular expressions only, each masked as [SECRET].

Each rule marks the secret part with a group named "secret", so only that part is replaced:
"password: hunter2" becomes "password: [SECRET]". detect-secrets is deferred until it is evaluated.

Written-out forms ("the password is hunter2", "API key was sk-live-1234") are caught too, but only
when the value looks like a secret: at least 4 characters with a digit or a symbol in it. That keeps
ordinary sentences such as "the password is reset every 90 days" or "the token is valid" intact.
A value in quotes is masked whole; trailing sentence punctuation is left in place.
"""
import re

KEYWORDS = (r"(?:password|passwd|passphrase|passcode|pwd|client[_ -]?secret|secret[_ -]?key|secret"
            r"|access[_ -]?key|api[_ -]?key|token)")

SECRET_RULES = [
    r"(?P<secret>-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----)",
    r"\b(?P<secret>AKIA[0-9A-Z]{16})\b",                                    # AWS access key ID
    r"\b(?P<secret>gh[pousr]_[A-Za-z0-9]{36})\b",                           # GitHub token
    r"\b(?P<secret>eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,})",                    # JSON Web Token
    r"(?i)\bbearer\s+(?P<secret>[\w.+/~=-]{16,})",                          # Bearer token
    r"://[^\s:/@]+:(?P<secret>(?!\[SECRET\])[^\s@/]+)@",                    # password inside a URL
    rf"(?i)\b{KEYWORDS}\s*[:=]\s*(?P<secret>(?!\[SECRET\])\S+)",             # password: hunter2
]
SECRET_PATTERNS = [re.compile(rule) for rule in SECRET_RULES]

# "password is hunter2", "my api key was 'sk-1234'": checked further before it counts
PHRASE_PATTERN = re.compile(
    rf"(?i)\b{KEYWORDS}\s+(?:is|was|will\s+be)\s*:?\s+(?P<secret>(?!\[SECRET\])\S+)")
QUOTES = "\"'`"
TRAILING = ".,;:!?)]}" + QUOTES
SYMBOLS = set("!@#$%^&*_+=~-/\\|<>?.")


def looks_like_secret(value: str) -> bool:
    return len(value) >= 4 and any(c.isdigit() or c in SYMBOLS for c in value)


def _phrase_value(text: str, start: int, end: int) -> tuple[int, int]:
    """The value itself: inside its quotes if quoted, without trailing sentence punctuation."""
    value = text[start:end]
    if value[0] in QUOTES:
        close = value.find(value[0], 1)
        if close > 1:
            return start + 1, start + close
        start, value = start + 1, value[1:]
    return start, start + len(value.rstrip(TRAILING))


def secret_spans(text: str) -> list[tuple[int, int, str]]:
    """(start, end, "SECRET") for every secret found, possibly overlapping."""
    spans = [(m.start("secret"), m.end("secret"), "SECRET")
             for pattern in SECRET_PATTERNS for m in pattern.finditer(text)]
    for m in PHRASE_PATTERN.finditer(text):
        start, end = _phrase_value(text, m.start("secret"), m.end("secret"))
        if end > start and looks_like_secret(text[start:end]):
            spans.append((start, end, "SECRET"))
    return spans
