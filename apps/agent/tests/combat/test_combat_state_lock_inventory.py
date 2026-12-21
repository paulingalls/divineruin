import ast
import asyncio
from collections import Counter
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from combat._helpers import _declarations, _make_combat_state
from combat.test_combat_resolution_roles import _boss_combat_state
from combat.test_start_combat import _make_start_combat_mocks
from livekit.agents.llm import ToolError
from sample_fixtures import make_context
from test_veil_ward_tools import _combat_mod, _in_combat, _invoke, _mocks, _player

from combat_init import _start_combat_impl
from combat_turn import _consume_legendary_action_impl, _declare_phase_impl
from session_data import CombatState

_AGENT_ROOT = Path(__file__).resolve().parents[2]
_REPO_ROOT = _AGENT_ROOT.parents[1]
# The reaction checkpoint shares the unlocked activation body; only the locked reaction branch
# passes prepared_spend, and the save raises at runtime unless combat_state_lock is held.
EXEMPT_FULL_STATE_SAVES: frozenset[tuple[str, str]] = frozenset(
    {("ability_tools.py", "_request_ability_activation_unlocked")}
)


def test_session_data_exposes_only_combat_state_lock():
    old_name = "_".join(("combat", "end", "lock"))
    session = make_context().userdata
    assert hasattr(session, "combat_state_lock")
    assert not hasattr(session, old_name)


class _ObservedLock:
    def __init__(self):
        self._lock = asyncio.Lock()
        self.attempted = asyncio.Event()

    async def acquire(self):
        self.attempted.set()
        return await self._lock.acquire()

    def release(self):
        self._lock.release()

    def locked(self):
        return self._lock.locked()

    async def __aenter__(self):
        await self.acquire()
        return self

    async def __aexit__(self, *_exc):
        self.release()


def _save_references() -> Counter:
    """Return every production reference to save_combat_state, including aliases."""
    found = Counter()

    for path in sorted(_AGENT_ROOT.glob("*.py")):
        tree = ast.parse(path.read_text())
        aliases = {
            alias.asname or alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
            if alias.name == "save_combat_state"
        }

        def visit(node, function="<module>", parent=None, *, module_name=path.name, imported_aliases=aliases):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                function = node.name
            if isinstance(node, ast.ImportFrom) and any(alias.name == "save_combat_state" for alias in node.names):
                found[(module_name, function, "import")] += 1
            if isinstance(node, ast.Attribute) and node.attr == "save_combat_state" and isinstance(node.ctx, ast.Load):
                found[
                    (module_name, function, "call" if isinstance(parent, ast.Call) and parent.func is node else "value")
                ] += 1
            if (
                isinstance(node, ast.Name)
                and node.id in ({"save_combat_state"} | imported_aliases)
                and isinstance(node.ctx, ast.Load)
            ):
                found[
                    (module_name, function, "call" if isinstance(parent, ast.Call) and parent.func is node else "value")
                ] += 1
            for child in ast.iter_child_nodes(node):
                visit(child, function, node)

        visit(tree)
    return found


def _is_session_lock(node: ast.AST) -> bool:
    return isinstance(node, ast.AsyncWith) and any(
        isinstance(item.context_expr, ast.Attribute) and item.context_expr.attr == "combat_state_lock"
        for item in node.items
    )


def _registered_investigators(trees):
    for module_name, tree in trees.items():
        if not module_name.endswith("_registration.py"):
            continue
        for register in tree.body:
            if not isinstance(register, ast.FunctionDef) or register.name != "register":
                continue
            modules = {
                alias.asname or alias.name: alias.name + ".py"
                for node in register.body
                if isinstance(node, ast.Import)
                for alias in node.names
            }
            for node in ast.walk(register):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "DiscoveryInvestigation"
                ):
                    callback = node.args[1]
                    assert isinstance(callback, ast.Attribute) and isinstance(callback.value, ast.Name)
                    yield modules[callback.value.id], callback.attr


def _name_references(trees=None):
    trees = trees or {path.name: ast.parse(path.read_text()) for path in sorted(_AGENT_ROOT.glob("*.py"))}
    investigators = tuple(_registered_investigators(trees))
    refs = {}
    for module_name, tree in trees.items():
        modules = {
            alias.asname or alias.name: alias.name + ".py"
            for node in tree.body
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        imports = {
            alias.asname or alias.name: (node.module + ".py", alias.name)
            for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.module
            for alias in node.names
        }
        local = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}

        def visit(node, owner, under_lock, *, module_name=module_name, imports=imports, local=local, modules=modules):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                owner = (module_name, node.name)
                under_lock = any(
                    isinstance(decorator, ast.Name)
                    and imports.get(decorator.id) == ("condition_consume.py", "serialize_combat_check")
                    for decorator in node.decorator_list
                )
            under_lock = under_lock or _is_session_lock(node)
            target = None
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                target = imports.get(node.id) or ((module_name, node.id) if node.id in local else None)
            elif (
                isinstance(node, ast.Attribute)
                and isinstance(node.ctx, ast.Load)
                and isinstance(node.value, ast.Name)
                and node.value.id in modules
            ):
                target = (modules[node.value.id], node.attr)
            if target is not None:
                refs.setdefault(target, set()).add((owner, under_lock))
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "run"
                and isinstance(node.value, ast.Name)
                and node.value.id == "investigation"
            ):
                # Attribute the callback to its dispatch site, where the caller's lock matters.
                for investigator in investigators:
                    refs.setdefault(investigator, set()).add((owner, under_lock))
            for child in ast.iter_child_nodes(node):
                visit(child, owner, under_lock)

        visit(tree, (module_name, "<module>"), False)
    return refs


def _reached_only_under_lock(function, refs, seen=frozenset()):
    if function in seen:
        return True
    referrers = refs.get(function)
    if not referrers:
        return False
    return all(locked or _reached_only_under_lock(referrer, refs, seen | {function}) for referrer, locked in referrers)


def test_combat_check_decorator_reaches_its_wrapped_function_under_lock():
    tree = ast.parse((_AGENT_ROOT / "condition_consume.py").read_text())
    serialized = next(
        node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef) and node.name == "serialized"
    )
    locked = next(node for node in ast.walk(serialized) if _is_session_lock(node))
    assert any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "function"
        for node in ast.walk(locked)
    )


def test_full_state_save_sites_match_the_inventory():
    expected = Counter(
        {
            ("combat_round_checkpoint.py", "capture", "call"): 1,
            ("session_end.py", "_end_departing_concentration", "call"): 1,
            ("still_illusions.py", "investigate", "call"): 1,
            ("condition_consume.py", "persist_combat_consumption", "call"): 1,
            ("check_tools.py", "_finish_save", "call"): 1,
            ("veil_ward_tools.py", "_activate_veil_ward_locked", "call"): 1,
            ("veil_ward_tools.py", "_dismiss_impl", "call"): 1,
            ("combat_turn.py", "_declare_phase_locked", "call"): 1,
            ("combat_resolve_phase.py", "_resolve_phase_locked", "call"): 1,
            ("combat_phase_recovery.py", "phase_transaction_with_recovery", "call"): 1,
            ("combat_turn.py", "_consume_legendary_action_locked", "call"): 1,
            ("combat_death_save.py", "_request_death_save_locked", "call"): 1,
            ("draethar_inner_fire.py", "_inner_fire_locked", "call"): 1,
            ("draethar_inner_fire.py", "resume_inner_fire", "call"): 1,
            ("mage_warding_direct.py", "settle", "call"): 1,
            ("ability_tools.py", "_request_ability_activation_unlocked", "call"): 1,
            ("spell_reaction_activation.py", "_activate_locked", "call"): 1,
            ("unbound_tools.py", "_activate_milestone_locked", "call"): 1,
            ("patron_ability_tools.py", "_spend_activation", "call"): 1,
            ("patron_ability_tools.py", "_activate_combat_damage", "call"): 1,
        }
    )
    assert _save_references() == expected


def test_every_full_state_save_is_reached_only_under_the_session_lock():
    refs = _name_references()
    savers = {(module, function) for module, function, _kind in _save_references()}
    unlocked = {saver for saver in savers if not _reached_only_under_lock(saver, refs)}
    assert unlocked == EXEMPT_FULL_STATE_SAVES


async def _run_writer(name, observations):
    if name.startswith("veil_"):
        ctx, db_mod, queries, persistence, ward_mut = _mocks(_player())
        combat = _in_combat(ctx)
        combat.veil_ward = {"source": "cleric", "rounds_remaining": None} if name == "veil_dismiss" else None
        mutations = _combat_mod()
        mutations.save_combat_state = AsyncMock(
            side_effect=lambda *_args, **_kwargs: observations.append(ctx.userdata.combat_state_lock.locked())
        )
        await _invoke(
            ctx,
            db_mod,
            queries,
            persistence,
            ward_mut,
            active=name == "veil_raise",
            combat_mod=mutations,
        )
        return
    if name == "declare_phase":
        ctx = make_context()
        ctx.userdata.combat_state = _make_combat_state()
        mutations = MagicMock(
            save_combat_state=AsyncMock(
                side_effect=lambda *_args, **_kwargs: observations.append(ctx.userdata.combat_state_lock.locked())
            )
        )
        await _declare_phase_impl(ctx, _declarations(), mutations=mutations)
        return
    if name == "consume_legendary_action":
        ctx = make_context()
        ctx.userdata.combat_state = _boss_combat_state()
        mutations = MagicMock(
            save_combat_state=AsyncMock(
                side_effect=lambda *_args, **_kwargs: observations.append(ctx.userdata.combat_state_lock.locked())
            )
        )
        await _consume_legendary_action_impl(ctx, "warlord_1", mutations=mutations)
        return
    assert name == "combat_init", name
    ctx = make_context()
    mutations, queries, content = _make_start_combat_mocks()
    mutations.save_combat_state = AsyncMock(
        side_effect=lambda *_args, **_kwargs: observations.append(ctx.userdata.combat_state_lock.locked())
    )
    await _start_combat_impl(
        ctx,
        "goblin_patrol",
        "Ambush!",
        mutations=mutations,
        queries=queries,
        relationship_queries=queries,
        content=content,
    )


@pytest.mark.parametrize(
    "writer", ["combat_init", "consume_legendary_action", "declare_phase", "veil_dismiss", "veil_raise"]
)
async def test_formerly_unlocked_writer_saves_under_the_session_lock(writer, mock_combat_agent_factory):
    seen = []
    await _run_writer(writer, seen)
    assert seen == [True]


class _OrderTransaction:
    def __init__(self, session, observations):
        self.session = session
        self.observations = observations
        self.conn = object()

    async def __aenter__(self):
        self.observations.append(self.session.combat_state_lock.locked())
        return self.conn

    async def __aexit__(self, *_exc):
        return False


@pytest.mark.parametrize("active", [True, False], ids=["raise", "dismiss"])
async def test_veil_ward_takes_session_lock_before_transaction(active):
    ctx, db_mod, queries, persistence, ward_mut = _mocks(_player(), remaining=None)
    combat = _in_combat(ctx)
    if not active:
        combat.veil_ward = {"source": "cleric", "rounds_remaining": None}
    observations = []
    db_mod.transaction = lambda: _OrderTransaction(ctx.userdata, observations)

    await _invoke(ctx, db_mod, queries, persistence, ward_mut, active=active)

    assert observations == [True]


EXISTING_STATE_MUTATORS = {"veil_raise", "veil_dismiss", "declare_phase", "consume_legendary_action"}


@pytest.mark.parametrize("writer", sorted(EXISTING_STATE_MUTATORS))
async def test_concurrent_holder_change_survives_real_full_state_mutator(writer):
    save_reached = asyncio.Event()
    continue_save = asyncio.Event()
    saved = []

    async def save(_combat_id, payload, **_kwargs):
        saved.append(payload)
        save_reached.set()
        await continue_save.wait()

    if writer.startswith("veil_"):
        ctx, db_mod, queries, persistence, ward_mut = _mocks(_player())
        state = _in_combat(ctx)
        state.veil_ward = {"source": "cleric", "rounds_remaining": None} if writer == "veil_dismiss" else None
        mutations = _combat_mod()
        mutations.save_combat_state = AsyncMock(side_effect=save)

        async def invoke():
            await _invoke(
                ctx,
                db_mod,
                queries,
                persistence,
                ward_mut,
                active=writer == "veil_raise",
                combat_mod=mutations,
            )
    elif writer == "declare_phase":
        ctx = make_context()
        ctx.userdata.combat_state = _make_combat_state()
        mutations = MagicMock(save_combat_state=AsyncMock(side_effect=save))

        async def invoke():
            await _declare_phase_impl(ctx, _declarations(), mutations=mutations)
    else:
        ctx = make_context()
        ctx.userdata.combat_state = _boss_combat_state()
        mutations = MagicMock(save_combat_state=AsyncMock(side_effect=save))

        async def invoke():
            await _consume_legendary_action_impl(ctx, "warlord_1", mutations=mutations)

    lock = _ObservedLock()
    ctx.userdata.combat_state_lock = lock
    await lock.acquire()
    lock.attempted.clear()
    holder_state = CombatState.from_dict(ctx.userdata.combat_state.to_dict())
    holder_state.round_number += 10
    task = asyncio.create_task(invoke())
    attempted = asyncio.create_task(lock.attempted.wait())
    reached = asyncio.create_task(save_reached.wait())
    _done, pending = await asyncio.wait({attempted, reached}, return_when=asyncio.FIRST_COMPLETED)
    for wait in pending:
        wait.cancel()

    saved.append(holder_state.to_dict())
    ctx.userdata.combat_state = holder_state
    lock.release()
    continue_save.set()
    await task

    assert len(saved) == 2
    for final in (ctx.userdata.combat_state, CombatState.from_dict(saved[-1])):
        assert final.round_number == holder_state.round_number
        if writer == "veil_raise":
            assert final.veil_ward is not None
        elif writer == "veil_dismiss":
            assert final.veil_ward is None
        elif writer == "declare_phase":
            assert final.beat == "resolution"
        else:
            boss = final.get_participant("warlord_1")
            assert boss is not None and boss.legendary_actions == 0


async def test_two_concurrent_combat_starts_create_one_row_and_refuse_one(mock_combat_agent_factory):
    ctx = make_context()
    lock = _ObservedLock()
    ctx.userdata.combat_state_lock = lock
    mutations, queries, content = _make_start_combat_mocks()
    first_save = asyncio.Event()
    release_first = asyncio.Event()
    saved_ids = []

    async def save(combat_id, _payload, *, conn):
        saved_ids.append(combat_id)
        if len(saved_ids) == 1:
            first_save.set()
            await release_first.wait()

    mutations.save_combat_state = AsyncMock(side_effect=save)
    first = asyncio.create_task(
        _start_combat_impl(
            ctx,
            "goblin_patrol",
            "First",
            mutations=mutations,
            queries=queries,
            relationship_queries=queries,
            content=content,
        )
    )
    reached = asyncio.create_task(first_save.wait())
    done, _ = await asyncio.wait({first, reached}, return_when=asyncio.FIRST_COMPLETED)
    if first in done:
        reached.cancel()
        pytest.fail(f"First entry returned before its save: {await first}")
    lock.attempted.clear()
    second = asyncio.create_task(
        _start_combat_impl(
            ctx,
            "goblin_patrol",
            "Second",
            mutations=mutations,
            queries=queries,
            relationship_queries=queries,
            content=content,
        )
    )
    attempted = asyncio.create_task(lock.attempted.wait())
    second_save = asyncio.create_task(_wait_for_second(saved_ids))
    _done, pending = await asyncio.wait({attempted, second_save}, return_when=asyncio.FIRST_COMPLETED)
    for wait in pending:
        wait.cancel()
    release_first.set()
    results = await asyncio.gather(first, second, return_exceptions=True)

    errors = [result for result in results if isinstance(result, ToolError)]
    assert len(set(saved_ids)) == 1
    assert len(errors) == 1 and "Already in combat" in str(errors[0])
    assert ctx.userdata.combat_state.combat_id == saved_ids[0]
    assert content.get_encounter_template.await_count == 1


async def _wait_for_second(items):
    while len(items) < 2:
        await asyncio.sleep(0)
