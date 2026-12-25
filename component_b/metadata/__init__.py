"""M1: metadata enrichment and validation."""

from .enrich import enrich
from .rules import FOLDER_RULES, doc_type_from_path

__all__ = ["FOLDER_RULES", "doc_type_from_path", "enrich"]
