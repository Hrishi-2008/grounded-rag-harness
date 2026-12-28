"""Folder-to-doc_type rule table (first match wins). Deterministic and auditable."""

from fnmatch import fnmatchcase

FOLDER_RULES: tuple[tuple[str, str], ...] = (
    ("/hr/policies/*", "policy"),
    ("/*/policies/*", "policy"),
    ("/*/sops/*", "sop"),
    ("/*/contracts/*", "contract"),
    ("/*/faq/*", "faq"),
)


def doc_type_from_path(source_path: str) -> str | None:
    path = source_path.replace("\\", "/").lower()
    if not path.startswith("/"):
        path = "/" + path
    for pattern, doc_type in FOLDER_RULES:
        if fnmatchcase(path, pattern):
            return doc_type
    return None
