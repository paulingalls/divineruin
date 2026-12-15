"""Admit the registered state maps on saved and newly produced participants."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

EntryValidator = Callable[[dict, dict, int], None]


@dataclass(frozen=True)
class ParticipantMap:
    field: str
    legacy_keys: Mapping[str, str]
    owner_for: Callable[[str], EntryValidator | None] | None
    registry_name: str
    legacy_error: str
    map_error: str
    owner_error: str
    entry_error: str


def validate_participant_maps(actor: dict, round_number: int, *maps: Callable[[], ParticipantMap]) -> None:
    actor_id = actor["id"]
    for build_map in maps:
        spec = build_map()
        for key, migration in spec.legacy_keys.items():
            if key in actor:
                raise ValueError(spec.legacy_error.format(actor=actor_id, key=key, migration=migration))
        entries = actor.get(spec.field, {})
        if not isinstance(entries, dict):
            raise ValueError(spec.map_error.format(actor=actor_id))
        if not entries:
            continue
        if spec.owner_for is None:
            raise ValueError(f"{actor_id}: {spec.registry_name} registry is not loaded")
        for key, entry in entries.items():
            try:
                validator = spec.owner_for(key)
            except KeyError:
                raise ValueError(spec.owner_error.format(actor=actor_id, key=key)) from None
            if not isinstance(entry, dict):
                raise ValueError(spec.entry_error.format(actor=actor_id, key=key))
            if validator is not None:
                validator(actor, entry, round_number)
