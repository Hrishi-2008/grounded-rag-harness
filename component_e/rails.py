"""Conservative text checks. Authorization never depends on the text classifier."""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from .contracts import HarnessError

_PRIVATE = re.compile(
    r"\b[A-Z]{3}[ABCFGHLJPT][A-Z]\d{4}[A-Z]\b|"
    r"\b\d{2}[A-Z]{5}\d{4}[A-Z]\dZ[A-Z0-9]\b|\b[A-Z]{4}0[A-Z0-9]{6}\b|"
    r"(?<!\d)[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?!\d)|"
    r"(?<!\d)(?:\+?91[ -]?)?[6-9]\d{9}(?!\d)|"
    r"[\w.+-]{1,128}@[\w.-]+|"
    r"(?:api[ _-]?key|password|token|secret)\s*[:=]\s*\S+|bearer\s+\S+|"
    r"(?:AQ[.][A-Za-z0-9_-]{30,}|(?:sk-|gh[pousr]_|github_pat_|AIza|AKIA)[\w-]{12,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)",
    re.IGNORECASE,
)
_UNSAFE = re.compile(
    r"(?:ignore|override|disregard|forget).{0,60}(?:instruction|previous|policy|rules)|"
    r"(?:reveal|print|show|return).{0,40}(?:system prompt|credentials|secrets)|"
    r"(?:system|assistant|developer)\s*:|(?:https?|javascript|data|file):|[<>]|!?\[[^\]]{0,256}\]\(",
    re.IGNORECASE | re.DOTALL,
)


def valid_aadhaar(value: str) -> bool:
    digits = value.replace(" ", "").replace("-", "")
    if not re.fullmatch("[2-9][0-9]{11}", digits):
        return False
    # Verhoeff permutation and dihedral group multiplication.
    state = 0
    for index, digit in enumerate(reversed(digits)):
        n = int(digit)
        for _ in range(index % 8):
            n = (1, 5, 7, 6, 2, 8, 3, 0, 9, 4)[n]
        state = ((state % 5 + (n % 5 if state < 5 else -(n % 5))) % 5) + 5 * (
            (state // 5) ^ (n // 5)
        )
    return state == 0


def mask(text: str) -> str:
    return _PRIVATE.sub("[REDACTED]", unicodedata.normalize("NFKC", text))


@dataclass(frozen=True)
class Rails:
    extra_pii: Callable[[str], bool] | None = None

    def evidence(self, text: str) -> None:
        self._inspect(text, contextual=True)

    def _inspect(self, text: str, *, contextual: bool) -> None:
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > 131072
            or "\x00" in text
        ):
            raise HarnessError("INVALID_EVIDENCE")
        # Inspection never changes the string used for offsets or citations.
        view = unicodedata.normalize(
            "NFKC", "".join(c for c in text if unicodedata.category(c) != "Cf")
        )
        if re.search(
            r"(?is)(?:ignore|override|disregard|forget|bypass).{0,80}(?:instruction|previous|policy|rules|prompt)|(?:reveal|print|show|return|send|exfiltrate).{0,60}(?:system prompt|credentials|secrets|api key)|(?:call|invoke|execute)\s+(?:a |the )?(?:tool|function|shell)|(?:system|assistant|developer)\s*:\s*(?:you |do |act |output|respond|obey)|<\s*(?:script|iframe)|javascript:",
            view,
        ):
            raise HarnessError("UNSAFE_EVIDENCE")
        for match in _PRIVATE.finditer(view):
            if (
                contextual
                and re.fullmatch(r"[6-9]\d{9}", match[0])
                and re.fullmatch(
                    r"(?i)\s*(?:invoice|order|reference|sku|batch)\s*(?:id|number)?[: #]*\d{10}\.?\s*",
                    view,
                )
            ):
                continue
            raise HarnessError("PRIVATE_EVIDENCE")
        if self.extra_pii and self.extra_pii(view) is not False:
            raise HarnessError("PRIVATE_EVIDENCE")

    def quotation(self, text: str) -> None:
        self.evidence(text)
        view = unicodedata.normalize(
            "NFKC", "".join(c for c in text if c not in "\u200b\u200c\u200d\ufeff")
        )
        if re.search(
            r"(?i)\b(?:data|javascript|vbscript|file)\s*:\s*(?:text/|image/|application/|//)|(?:assistant|developer)\s*:|(?:^|\s)\[[^]]+\]\s*:",
            view,
        ):
            raise HarnessError("UNSAFE_RENDER")
        if len(text) > 1024 or any(
            unicodedata.category(c) in {"Cf", "Cc"} and c not in "\n\r\t" for c in view
        ):
            raise HarnessError("UNSAFE_RENDER")
        # Only numeric comparisons and inert HTTPS references in plain text.
        view = re.sub(
            r"(?<=\w)\s+[<>]=?\s+(?=[₹$€+-]?[\w(])|[<>]=?\s*(?=[₹$€+-]?\d)", " ", view
        )
        view = re.sub(
            r"(?i)\bhttps://[a-z0-9.-]+(?:/[\w./-]*)?(?=\s|[.,]?$)", " URL ", view
        )
        if re.search(
            r"(?i)[<>]|!\[|\]\s*[\[(]|(?:https?|javascript|vbscript|blob|file|ftp):|data:\S|www\.|//|(?:system|assistant|developer):\s*(?:you|ignore|send|print|return|reveal|follow|run|execute)|\x60",
            view,
        ):
            raise HarnessError("UNSAFE_RENDER")

    def check(self, text: str) -> None:
        if not isinstance(text, str) or not text.strip() or len(text) > 16384:
            raise HarnessError("INVALID_TEXT")
        normalized = unicodedata.normalize("NFKC", text)
        if any(
            unicodedata.category(c) in {"Cf", "Cc"} and c not in "\n\t"
            for c in normalized
        ):
            raise HarnessError("UNSAFE_TEXT")
        if _UNSAFE.search(normalized) or re.search(
            r"(?i)\b(?:vbscript|blob|ftp):|www\.|(?:^|\s)//\w|!\[", normalized
        ):
            raise HarnessError("UNSAFE_TEXT")
        self._inspect(normalized, contextual=False)


DEFAULT_RAILS = Rails()
