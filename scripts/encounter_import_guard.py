"""Keep encounter families out of the engine and enforce generic content import boundaries."""

import ast
import json
from collections import Counter
from collections.abc import Iterator

if __package__:
    from .engine_string_literals import constant_string
    from .game_pack import ROOT, pack_file
else:
    from engine_string_literals import constant_string
    from game_pack import ROOT, pack_file

AGENT = ROOT / "apps/agent"
INVENTORY = ROOT / "scripts/encounter-import-sites.json"
Site = tuple[str, str, str, str, str | None, str]


def content_modules() -> set[str]:
    def read(name: str) -> list[dict]:
        return json.loads(pack_file(name).read_text(encoding="utf-8"))

    prefixes = (
        {row["god_id"] for row in read("gods.json")}
        | {row["id"] for row in read("racial_resonance_bonuses.json")}
        | {row["id"].split("_")[1] for row in read("encounter_templates.json") if row["id"].startswith("hollow_")}
        | {"wild", "lost", "first", "mentor"}
    )
    providers = {
        module
        for manifest in ("scene_encounters.json", "encounter_families.json")
        for module in json.loads(pack_file(manifest).read_text(encoding="utf-8")).values()
    }
    return providers | {path.stem for path in AGENT.glob("*.py") if path.stem.split("_")[0] in prefixes}


def family_vocabulary() -> tuple[set[str], set[str], set[str]]:
    """Return encounter keys, encounter-only terms and registered ability keys."""

    def read(name: str):
        return json.loads(pack_file(name).read_text(encoding="utf-8"))

    def kinds(value) -> set[str]:
        if isinstance(value, dict):
            found = {value["kind"]} if isinstance(value.get("kind"), str) else set()
            return found.union(*(kinds(item) for item in value.values()))
        if isinstance(value, list):
            return set().union(*(kinds(item) for item in value))
        return set()

    keys = set(read("encounter_families.json"))
    creatures = read("creatures.json")
    rows = creatures if isinstance(creatures, list) else list(creatures.values())
    owners = [row for row in rows if row.get("encounter_family")]
    others = [row for row in rows if not row.get("encounter_family")]
    shared = set().union(*(kinds(row) for row in others))
    terms = {row["id"] for row in owners} | (set().union(*(kinds(row) for row in owners)) - shared)
    return keys, terms, set(read("ability_modules.json"))


def dynamic_module(node: ast.Call) -> str | None:
    match node:
        case (
            ast.Call(func=ast.Name(id="__import__" | "import_module"))
            | ast.Call(func=ast.Attribute(attr="import_module"))
        ):
            argument = (
                node.args[0]
                if node.args
                else next(
                    (keyword.value for keyword in node.keywords if keyword.arg == "name"),
                    None,
                )
            )
            if argument is not None:
                return constant_string(argument)
    return None


def import_sites(
    path: str,
    node: ast.AST,
    modules: set[str] | None = None,
    *,
    scope: tuple[str, ...] = (),
) -> Iterator[tuple[Site, int]]:
    if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        scope = (*scope, node.name)
    if isinstance(node, ast.Import) or (isinstance(node, ast.ImportFrom) and node.level == 0 and node.module):
        form = "from" if isinstance(node, ast.ImportFrom) else "import"
        for alias in node.names:
            module = node.module if isinstance(node, ast.ImportFrom) else alias.name
            assert module is not None
            top = module.split(".")[0]
            name = alias.name if form == "from" else None
            binding = alias.asname or name or top
            if modules is None or top in modules:
                yield (
                    (path, ".".join(scope) or "<module>", form, module, name, binding),
                    node.lineno,
                )
    elif isinstance(node, ast.Call) and (module := dynamic_module(node)) is not None:
        top = module.split(".")[0]
        if modules is None or top in modules:
            yield (
                (path, ".".join(scope) or "<module>", "dynamic", module, None, top),
                node.lineno,
            )
    for child in ast.iter_child_nodes(node):
        yield from import_sites(path, child, modules, scope=scope)


def read_inventory() -> Counter[Site]:
    rows = json.loads(INVENTORY.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError(f"{INVENTORY.name}: expected a list of import sites")
    sites: Counter[Site] = Counter()
    for path, scope, form, module, name, binding in rows:
        if (
            any(not isinstance(value, str) or not value for value in (path, scope, module, binding))
            or form not in ("from", "import")
            or (form == "from" and (not isinstance(name, str) or not name))
            or (form == "import" and name is not None)
        ):
            raise ValueError(f"{INVENTORY.name}: invalid import site {path, scope, form, module, name, binding!r}")
        sites[path, scope, form, module, name, binding] += 1
    return sites


def main() -> int:
    allowed = read_inventory()
    combat = set(AGENT.glob("combat_*.py"))
    creatures = set(AGENT.glob("creature_*.py"))
    modules = content_modules()
    if not combat or not creatures or not modules:
        raise ValueError("Encounter import guard requires combat sources, creature sources and content modules")
    generic_sources = combat | creatures | {AGENT / "reaction_windows.py"}
    manifests = sorted((ROOT / "games").glob("*/content/encounter_families.json"))
    if not manifests:
        raise ValueError("Encounter import guard requires encounter family manifests")
    family_prefixes = tuple(
        f"{key}_" for manifest in manifests for key in json.loads(manifest.read_text(encoding="utf-8"))
    )

    def is_family(module: str) -> bool:
        return module.startswith(family_prefixes)

    family_modules = {path.stem for path in AGENT.glob("*.py") if is_family(path.stem)}
    observed: Counter[Site] = Counter()
    failed = False
    for path in sorted(set(AGENT.glob("*.py")) | generic_sources):
        generic_source = path in generic_sources
        family_source = is_family(path.stem)
        if family_source and not generic_source:
            continue
        relative = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)

        family_import_lines: set[int] = set()
        for site, lineno in import_sites(relative, tree):
            _, scope, form, module, name, binding = site
            target = module.split(".")[0]
            description = f"in {scope}: {form} {module} {name or ''} binds {binding}"
            if not family_source and is_family(target):
                family_import_lines.add(lineno)
                print(f"{relative}:{lineno}: family import {description}")
                failed = True
                continue
            if not generic_source or target not in modules:
                continue
            observed[site] += 1
            if observed[site] > allowed[site]:
                print(f"{relative}:{lineno}: unlisted content import {description}")
                failed = True
        if not family_source:
            for node in ast.walk(tree):
                module = constant_string(node)
                if (
                    module is not None
                    and module.split(".")[0] in family_modules
                    and node.lineno not in family_import_lines
                ):
                    print(f"{relative}:{node.lineno}: family import name {module!r}")
                    failed = True
    for site, count in sorted((allowed - observed).items()):
        print(f"{INVENTORY.name}: remove {count} stale occurrence(s) of {site}")
        failed = True
    if not failed:
        print(f"Encounter import guard matched {observed.total()} content import bindings")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
