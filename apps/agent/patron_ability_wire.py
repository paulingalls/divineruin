"""Validation of server-authored patron HUD snapshots."""

from world_schema import schema_row_errors, schema_validator

_SNAPSHOT_SCHEMA = "wire/patron_snapshot.schema.json"


def validate_snapshot(payload: dict) -> None:
    if errors := schema_row_errors(schema_validator(_SNAPSHOT_SCHEMA), payload):
        raise ValueError(f"{_SNAPSHOT_SCHEMA}: {'; '.join(errors)}")
