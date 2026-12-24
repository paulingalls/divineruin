"""Admission for a location exit using facts from present party members."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class ExitFacts:
    flags: Collection[str]
    items: Collection[str]


def exit_allowed(requirement: str | None, members: Mapping[str, ExitFacts]) -> bool:
    if not requirement:
        return True
    for part in requirement.split("||"):
        branch = part.strip()
        if branch.startswith("item:"):
            if any(branch[5:] in member.items for member in members.values()):
                return True
        elif not branch.startswith("skill_check:") and any(branch in member.flags for member in members.values()):
            return True
    return False
