"""Pure selection of validated, authored archetype enhancements."""

from typing import NotRequired, TypedDict

from _gods_content import archetype_ids, load_gods


def synergy_for_patron(archetype_id: str, patron: dict) -> dict:
    """Select from the caller's catalog, preserving injected patron content."""
    if archetype_id not in archetype_ids():
        raise ValueError(f"Unknown archetype {archetype_id!r}.")
    matrix = patron["layer_4_synergy_matrix"]
    return matrix[archetype_id]


def get_archetype_synergy(archetype_id: str, patron_id: str) -> dict | None:
    """Return the complete row; only canonical Unbound ('none') returns None."""
    if archetype_id not in archetype_ids():
        raise ValueError(f"Unknown archetype {archetype_id!r}.")
    if patron_id == "none":
        return None
    patron = next((p for p in load_gods() if p["god_id"] == patron_id), None)
    if patron is None:
        raise ValueError(f"Unknown patron {patron_id!r}.")
    return synergy_for_patron(archetype_id, patron)


def _player_synergy(player: dict) -> dict | None:
    patron = (player.get("divine_favor") or {}).get("patron")
    return get_archetype_synergy(player["class"], patron) if patron not in (None, "none") else None


def has_engine_synergy(player: dict, implementation_id: str) -> bool:
    """Select an active implementation from the authoritative character's patron and class."""
    row = _player_synergy(player)
    return row is not None and has_engine_clause(row, implementation_id)


def wild_shape_bonus(player: dict) -> dict[str, str] | None:
    row = _player_synergy(player)
    implementation = "thyra_wild_shape"
    if row is not None and (clause := _engine_clause(row, implementation)) is not None:
        return {"id": implementation, "name": row["name"], "effect": clause["effect"]}
    return None


def has_engine_clause(synergy: dict, implementation_id: str) -> bool:
    return _engine_clause(synergy, implementation_id) is not None


def _engine_clause(synergy: dict, implementation_id: str) -> dict | None:
    return next(
        (
            clause
            for clause in synergy["clauses"]
            if clause["status"] == "active"
            and clause["resolution"] == "engine"
            and clause.get("implementation_id") == implementation_id
        ),
        None,
    )


class CraftingSynergyReceipt(TypedDict):
    id: str
    name: str
    bonus: int


def common_bond_crafting_bonus(player: dict) -> CraftingSynergyReceipt | None:
    patron = (player.get("divine_favor") or {}).get("patron")
    if patron in (None, "none"):
        return None
    row = get_archetype_synergy(player["class"], patron)
    implementation = "aelora_common_bond_crafting"
    if row is not None and has_engine_clause(row, implementation):
        return CraftingSynergyReceipt(id=implementation, name=row["name"], bonus=1)
    return None


class ContextSynergyReceipt(TypedDict):
    tag: str
    applied: bool
    bonus: int
    clause_id: str | None
    clause_name: str | None
    effect: str | None
    reason: str
    oath_justice: NotRequired[dict]
    automatic_discovery: NotRequired[dict]


def context_tags() -> frozenset[str]:
    return frozenset(
        clause["synergy_context"]
        for god in load_gods()
        for row in god["layer_4_synergy_matrix"].values()
        for clause in row["clauses"]
        if clause.get("kind") == "context_check"
    ) | {"none"}


def validate_synergy_context(tag: str) -> str:
    if not isinstance(tag, str) or tag not in context_tags():
        raise ValueError(f"Unknown synergy_context: {tag!r}")
    return tag


def context_skill_bonus(
    player: dict,
    skill: str,
    tag: str,
    *,
    player_id: str | None = None,
    in_combat: bool = False,
    auto_fail: bool = False,
) -> ContextSynergyReceipt | None:
    from oath_justice import CLAUSE, TAG, skill_receipt

    validate_synergy_context(tag)
    if tag == TAG:
        if player_id is None:
            raise ValueError("Justice at stake requires a player identity")
        receipt = skill_receipt(player, player_id, skill, in_combat=in_combat, auto_fail=auto_fail)
        return ContextSynergyReceipt(
            tag=tag,
            applied=bool(receipt["modifier"]),
            bonus=receipt["modifier"],
            clause_id=CLAUSE,
            clause_name="Oath of Justice",
            effect=None,
            reason=receipt["reason"],
            oath_justice=receipt,
        )
    if tag == "none":
        return None
    patron = (player.get("divine_favor") or {}).get("patron")
    row = get_archetype_synergy(player["class"], "none" if patron is None else patron)
    if row is not None:
        for clause in row["clauses"]:
            if (
                clause.get("synergy_context") == tag
                and clause["status"] == "active"
                and clause["resolution"] == "engine"
            ):
                applies = clause["skill"] is None or clause["skill"] == skill
                return ContextSynergyReceipt(
                    tag=tag,
                    applied=applies,
                    bonus=int(clause["bonus"]) if applies else 0,
                    clause_id=clause["implementation_id"],
                    clause_name=row["name"],
                    effect=clause["effect"],
                    reason="applied" if applies else "skill_mismatch",
                )
    return ContextSynergyReceipt(
        tag=tag, applied=False, bonus=0, clause_id=None, clause_name=None, effect=None, reason="unheld"
    )


def discovery_skill_bonus(player: dict, skill: str) -> ContextSynergyReceipt | None:
    if skill != "investigation":
        return None
    patron = (player.get("divine_favor") or {}).get("patron")
    if patron is None:
        return None
    row = get_archetype_synergy(player["class"], patron)
    if row is None:
        return None
    clause = _engine_clause(row, "veythar_hidden_knowledge")
    if clause is None:
        return None
    return ContextSynergyReceipt(
        tag="hidden_information",
        applied=True,
        bonus=1,
        clause_id=clause["implementation_id"],
        clause_name=row["name"],
        effect=clause["effect"],
        reason="applied",
    )
