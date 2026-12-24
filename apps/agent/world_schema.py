"""Read JSON Schema contracts for authored world rows and wire payloads."""

import json
import re
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import ValidationError
from referencing import Registry, Resource
from referencing.exceptions import NoSuchResource
from referencing.jsonschema import DRAFT202012

_SCHEMA_DIR = Path(__file__).resolve().parents[2] / "schema"


_SCHEMA_BASE = "https://schemas.divineruin.invalid/"
_SCHEMA_FILENAME = re.compile(r"(?:wire/(?:events/)?)?[a-z][a-z0-9_]*\.schema\.json")


class ContentSchemaError(ValueError):
    """An authored row failed admission against an engine schema."""


@cache
def _read_schema(filename: str) -> dict:
    schema = json.loads((_SCHEMA_DIR / filename).read_text())
    Draft202012Validator.check_schema(schema)
    return schema


def _retrieve_schema(uri: str) -> Resource:
    filename = uri.removeprefix(_SCHEMA_BASE)
    if filename == uri or not _SCHEMA_FILENAME.fullmatch(filename):
        raise NoSuchResource(ref=uri)
    return DRAFT202012.create_resource(_read_schema(filename))


@cache
def _schema_registry() -> Registry:
    filenames = (path.relative_to(_SCHEMA_DIR).as_posix() for path in _SCHEMA_DIR.rglob("*.schema.json"))
    uris = (_SCHEMA_BASE + filename for filename in filenames if _SCHEMA_FILENAME.fullmatch(filename))
    # Retrieval extends an immutable registry, so reuse the crawled snapshot across validations.
    return Registry(retrieve=_retrieve_schema).with_resources((uri, _retrieve_schema(uri)) for uri in uris).crawl()


def schema_enum(filename: str, *path: str) -> tuple[str, ...]:
    """Read a closed vocabulary the engine schema owns, in authored order."""
    return tuple(_schema_node(filename, path)["enum"])


def check_vocabulary_keys(definition: str, keys: set[str]) -> None:
    expected = set(schema_enum("vocabulary.schema.json", "$defs", definition))
    if keys != expected:
        raise ValueError(
            f"{definition} table mismatch: missing={sorted(expected - keys)}, extra={sorted(keys - expected)}"
        )


def schema_definitions(filename: str) -> dict:
    return _read_schema(filename)["$defs"]


def schema_const(filename: str, *path: str) -> str:
    """Read a wire name from its schema declaration."""
    return _schema_node(filename, path)["const"]


def schema_pattern(filename: str, *path: str) -> str:
    """Read a schema pattern used by a runtime consumer."""
    return _schema_node(filename, path)["pattern"]


def _schema_node(filename: str, path: tuple[str, ...]) -> dict:
    node = _read_schema(filename)
    for key in path:
        node = node[key]
    return node


def _unique_spelling(_: Any, field: str, entries: Any, _schema: Any) -> Iterator[ValidationError]:
    if not isinstance(entries, list):
        return
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        value = entry.get(field) if isinstance(entry, dict) else None
        if not isinstance(value, str):
            continue
        spelling = value.strip().casefold()
        if spelling in seen:
            yield ValidationError(f"duplicate {field} {value!r}", path=[index, field])
        seen.add(spelling)


_SchemaValidator = validators.extend(Draft202012Validator, {"uniqueSpelling": _unique_spelling})


@cache
def schema_validator(filename: str, definition: str | None = None) -> Draft202012Validator:
    schema = _read_schema(filename)
    if definition is not None:
        schema = {"$defs": schema["$defs"], "$ref": f"#/$defs/{definition}"}
    return _SchemaValidator({"$id": _SCHEMA_BASE + filename, **schema}, registry=_schema_registry())


def _pointer(parts: list) -> str:
    return "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def schema_diagnostics(error: ValidationError, prefix: tuple[str, ...] = ()) -> list[str]:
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
    if error.context:
        return [message for leaf in error.context for message in schema_diagnostics(leaf, prefix)]
    return [f"{_pointer(path)}: {error.message}"]


def row_errors(kind: str, row: Any, *, definition: str | None = None, prefix: tuple[str, ...] = ()) -> list[str]:
    return schema_row_errors(schema_validator(f"{kind}.schema.json", definition), row, prefix)


def schema_row_errors(validator: Draft202012Validator, row: Any, prefix: tuple[str, ...] = ()) -> list[str]:
    return list(
        dict.fromkeys(message for error in validator.iter_errors(row) for message in schema_diagnostics(error, prefix))
    )


def validate_wire(filename: str, payload: object, *, identity: str | None = None) -> None:
    if errors := schema_row_errors(schema_validator(filename), payload):
        if identity is None:
            raise ValueError(f"{filename}: {'; '.join(errors)}")
        raise ValueError("; ".join(f"{filename}: {identity}: {message}" for message in errors))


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
        raise ContentSchemaError("; ".join(f"{filename}: {identity}: {message}" for message in errors))
