from dataclasses import replace
from typing import Any

import pytest

import encounter_registry


def replace_family(monkeypatch: pytest.MonkeyPatch, key: str, **changes: Any) -> None:
    # setitem keeps the installed lifecycle order; rebuilding from action_families() would reorder hooks.
    monkeypatch.setitem(encounter_registry._installed(), key, replace(encounter_registry._installed()[key], **changes))
