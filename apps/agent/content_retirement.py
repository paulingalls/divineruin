"""Read the retirement mark on validated content rows."""

from collections.abc import Mapping


def is_retired(row: Mapping[str, object]) -> bool:
    return "retired" in row
