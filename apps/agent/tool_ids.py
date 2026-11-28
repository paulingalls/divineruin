"""Identifier syntax shared by tool admission rules."""

import re

_ID_RE = re.compile(r"^[a-zA-Z0-9_-]+$")


def id_refusal(value: str, label: str) -> str | None:
    if not value or len(value) > 128 or not _ID_RE.match(value):
        return f"Invalid {label}: '{value[:64]}'"
    return None
