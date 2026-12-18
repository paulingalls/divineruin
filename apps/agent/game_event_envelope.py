"""Admit outgoing game events against their selected schema declarations."""

from functools import cache
from urllib.parse import urljoin

from jsonschema.exceptions import ValidationError

from world_schema import schema_definitions, schema_diagnostics, schema_validator

SCHEMA = "wire/game_event.schema.json"


@cache
def _published_definitions() -> dict[str, str]:
    definitions = schema_definitions(SCHEMA)
    result = {}
    for partition in definitions["publishedEvent"]["oneOf"]:
        for reference in definitions[partition["$ref"].rsplit("/", 1)[1]]["oneOf"]:
            key = reference["$ref"].rsplit("/", 1)[1]
            result[definitions[key]["properties"]["type"]["const"]] = key
    return result


def _diagnostic_source(definition: dict, error: ValidationError) -> str:
    node = definition
    for part in error.absolute_schema_path:
        if isinstance(node, dict) and "$ref" in node:
            return urljoin(SCHEMA, node["$ref"])
        node = node[part]
    return SCHEMA


def admit_game_event(event_type: str, payload: dict) -> dict:
    definition = _published_definitions().get(event_type)
    if definition is None:
        raise ValueError(f"{SCHEMA}: /type: unknown event type {event_type!r}")
    if isinstance(payload, dict):
        if "type" in payload:
            raise ValueError(f"{SCHEMA}: /type: payload must not supply its own type")
        packet = {"type": event_type, **payload}
    else:
        packet = payload

    validator = schema_validator(SCHEMA, definition)
    errors = list(validator.iter_errors(packet))
    if not isinstance(packet, dict):
        # Prefer the payload's object error over property or union diagnostics.
        errors.reverse()
        errors.sort(key=lambda error: error.validator != "type")
    errors.sort(key=lambda error: error.validator == "unevaluatedProperties")
    event_schema = schema_definitions(SCHEMA)[definition]
    for error in errors:
        if error.validator == "anyOf":
            error = next((child for child in error.context if _diagnostic_source(event_schema, child) != SCHEMA), error)
        source = _diagnostic_source(event_schema, error)
        if error.validator == "oneOf" and (tag := error.schema.get("discriminator")):
            property_name = tag["propertyName"]
            branch = next(
                (
                    index
                    for index, option in enumerate(error.validator_value)
                    if option["properties"][property_name]["const"] == error.instance.get(property_name)
                ),
                None,
            )
            if branch is None:
                raise ValueError(f"{source}: /{property_name}: invalid discriminator")
            error = next(child for child in error.context if child.schema_path[0] == branch)
        raise ValueError(f"{source}: {'; '.join(schema_diagnostics(error))}")
    return packet
