"""Clean text without changing facts.

Unicode NFC (not NFKC, which would turn the subscript in H₂O into a plain 2), control characters and
invisible break marks removed, accidental line breaks joined, runs of spaces collapsed. Symbols and units
are kept.
"""
import re
import unicodedata

# Invisible marks that only affect line breaking. Left in, they split words for search ("co\u00adoperate")
# and make Component E refuse the text. Zero-width joiners (U+200C, U+200D) stay: Indian scripts need them.
INVISIBLE = {"\u00ad", "\u200b", "\u2060", "\ufeff"}   # soft hyphen, zero-width space, word joiner, BOM


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = "".join(c for c in text
                   if c in "\n\t" or (unicodedata.category(c) != "Cc" and c not in INVISIBLE))
    text = re.sub(r"(?<=[\w,;])\n(?=[a-z0-9(])", " ", text)       # a sentence broken across lines
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()
