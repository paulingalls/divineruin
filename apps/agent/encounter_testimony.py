"""An authored witness and the encounter participants named in their testimony."""

from dataclasses import dataclass
from typing import cast


@dataclass
class Testimony:
    witness: str
    accused: list[str]

    @classmethod
    def from_dict(cls, row: object, label: str) -> "Testimony":
        from world_schema import validate_world_row

        validate_world_row("encounter_template", "combat state", label, row, definition="testimony")
        data = cast(dict, row)
        return cls(data["witness"], list(data["accused"]))
