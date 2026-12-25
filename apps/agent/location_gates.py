"""Apply gate decisions at entry and deliver each recorded opening once."""

import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import db
import db_content_queries
import db_exit_queries
from content_retirement import is_retired
from db_exit_queries import Connection
from exit_policy import GateFacts, blocking_gate, exit_allowed


@dataclass(frozen=True)
class Way:
    origin: str
    direction: str | None
    edge: dict | None
    destination: dict | None

    def gates(self) -> Iterator[dict]:
        for row in (self.destination, self.edge):
            if row is not None and "requires" in row:
                yield row

    def key(self, gate: dict) -> str:
        return json.dumps([self.origin, self.direction] if gate is self.edge else [gate["id"]])


async def refuse_entry(
    destination_id: str, way: Way, roster: Sequence[str], *, conn: Connection | None = None
) -> str | None:
    requirements = [gate["requires"] for gate in way.gates()]
    if not requirements:
        return None
    connection = conn or await db.get_pool()
    facts = await db_exit_queries.load_exit_facts(roster, requirements, conn=connection)
    gate = blocking_gate(way.edge, way.destination, facts)
    if gate is None:
        return None
    await connection.execute(
        """
        INSERT INTO public.gate_refusals (player_id, gate_key)
        SELECT player_id, $2 FROM unnest($1::text[]) AS player_id
        ON CONFLICT DO NOTHING
        """,
        roster,
        way.key(gate),
    )
    return json.dumps({"blocked": True, "destination": destination_id, "message": gate["blocked_hint"]})


async def evaluate_ways(
    identity: str,
    location: dict,
    roster: Sequence[str],
    *,
    content=db_content_queries,
    crossed: Way | None = None,
    describe: bool = False,
) -> tuple[dict[str, Way], GateFacts]:
    exits = location.get("exits", {})
    catalog = await content.get_all_locations() if exits else {}
    ways = {
        direction: Way(identity, direction, edge, catalog.get(edge["destination"])) for direction, edge in exits.items()
    }
    requirements = [gate["requires"] for way in ways.values() for gate in way.gates()]
    if describe and "requires" in location:
        requirements.append(location["requires"])
    if crossed is not None:
        requirements.extend(gate["requires"] for gate in crossed.gates())
    return ways, await db_exit_queries.load_exit_facts(roster, requirements) if requirements else GateFacts()


_GATE_FIELDS = {"requires", "blocked_hint", "open_hint"}


def visible_location(location: dict) -> dict:
    result = {key: value for key, value in location.items() if key not in _GATE_FIELDS}
    if "exits" in result:
        result["exits"] = {
            direction: {key: value for key, value in edge.items() if key not in _GATE_FIELDS}
            for direction, edge in result["exits"].items()
        }
    return result


async def describe_gates(
    location: dict, narration: dict, roster: Sequence[str], *, content=db_content_queries, crossed: Way | None = None
) -> dict:
    identity = location["id"]
    ways, facts = await evaluate_ways(identity, location, roster, content=content, crossed=crossed, describe=True)
    eligible = {}
    if "requires" in location and exit_allowed(location["requires"], facts):
        eligible[Way(identity, None, None, location).key(location)] = location["open_hint"]
    for direction, way in ways.items():
        if way.destination is not None and is_retired(way.destination):
            narration["exits"].pop(direction, None)
        elif (gate := blocking_gate(way.edge, way.destination, facts)) is not None:
            narration["exits"][direction]["obstruction"] = gate["blocked_hint"]
        else:
            eligible.update((way.key(gate), gate["open_hint"]) for gate in way.gates())
    if crossed is not None and blocking_gate(crossed.edge, crossed.destination, facts) is None:
        eligible.update((crossed.key(gate), gate["open_hint"]) for gate in crossed.gates())
    return await claim_openings(roster, eligible)


async def claim_openings(
    roster: Sequence[str], eligible: dict[str, str], *, opened: Sequence[str] = (), conn: Connection | None = None
) -> dict:
    if not eligible or not roster:
        return {}
    connection = conn or await db.get_pool()
    removed = await connection.fetch(
        """
        DELETE FROM public.gate_refusals
        WHERE player_id = ANY($1::text[]) AND gate_key = ANY($2::text[])
        RETURNING gate_key
        """,
        roster,
        list(eligible),
    )
    announced = set(opened) | {row["gate_key"] for row in removed}
    return opening_cues([line for key, line in eligible.items() if key in announced])


def opening_cues(lines: list[str]) -> dict:
    if not lines:
        return {}
    return {
        "gate_openings": {
            "instruction": "Tell the party these opening cues aloud now.",
            "lines": lines,
        }
    }
