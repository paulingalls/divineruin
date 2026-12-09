"""Read the engine's JSON Schema contracts for authored world rows."""

import json
from functools import cache
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

_SCHEMA_DIR = Path(__file__).resolve().parents[2] / "content" / "schema"


@cache
def _validator(kind: str, definition: str | None) -> Draft202012Validator:
    schema = json.loads((_SCHEMA_DIR / f"{kind}.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    if definition is not None:
        schema = {"$defs": schema["$defs"], "$ref": f"#/$defs/{definition}"}
    return Draft202012Validator(schema)


def _pointer(parts: list) -> str:
    return "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def _diagnostics(error: ValidationError, prefix: tuple[str, ...]) -> list[str]:
    path = [*prefix, *error.absolute_path]
    if error.validator == "required":
        instance = cast(dict, error.instance)
        return [
            f"{_pointer([*path, key])}: required property is missing"
            for key in cast(list[str], error.validator_value)
            if key not in instance
        ]
    if error.validator == "additionalProperties" and error.validator_value is False:
        instance = cast(dict, error.instance)
        properties = cast(dict, error.schema).get("properties", {})
        return [f"{_pointer([*path, key])}: unknown property" for key in sorted(instance.keys() - properties.keys())]
    if error.validator == "dependentRequired":
        instance = cast(dict, error.instance)
        dependencies = cast(dict[str, list[str]], error.validator_value)
        return [
            f"{_pointer([*path, key])}: required with {trigger!r}"
            for trigger, required in dependencies.items()
            if trigger in instance
            for key in required
            if key not in instance
        ]
    if error.context:
        return [message for leaf in error.context for message in _diagnostics(leaf, prefix)]
    return [f"{_pointer(path)}: {error.message}"]


def row_errors(kind: str, row: Any, *, definition: str | None = None, prefix: tuple[str, ...] = ()) -> list[str]:
    return list(
        dict.fromkeys(
            message
            for error in _validator(kind, definition).iter_errors(row)
            for message in _diagnostics(error, prefix)
        )
    )


def validate_world_row(
    kind: str,
    filename: str,
    identity: str,
    row: object,
    *,
    definition: str | None = None,
    prefix: tuple[str, ...] = (),
) -> None:
    if errors := row_errors(kind, row, definition=definition, prefix=prefix):
        raise ValueError("; ".join(f"{filename}: {identity}: {message}" for message in errors))
