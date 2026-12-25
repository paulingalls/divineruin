from dataclasses import replace
from typing import Any

import pytest

import encounter_registry
from encounter_places import AtPlace


def replace_family(monkeypatch: pytest.MonkeyPatch, key: str, **changes: Any) -> None:
    # setitem keeps the installed lifecycle order; rebuilding from action_families() would reorder hooks.
    family = encounter_registry._installed()[key]
    monkeypatch.setitem(encounter_registry._installed(), key, replace(family, **changes))


def replace_place_callback(monkeypatch: pytest.MonkeyPatch, key: str, role: str, callback: Any) -> None:
    family = encounter_registry._installed()[key]
    binding = getattr(family.places, role)
    assert isinstance(binding, AtPlace)
    replace_family(monkeypatch, key, places=replace(family.places, **{role: replace(binding, callback=callback)}))
