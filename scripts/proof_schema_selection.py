"""Assign acceptance schema keys from named readers and reference targets."""

import ast
import json
import re
from functools import cache
from pathlib import Path
from urllib.parse import unquote, urldefrag, urljoin

from proof_catalog_selection import SEED_REPRESENTATIVES
from proof_source_cache import source_ast, source_text

SCHEMA_BASE = "https://schemas.divineruin.invalid/"
CATALOG_SOURCE = "scripts/content_world_rows.py"
KIND_CALLS = {"validate_world_row", "row_errors", "WorldRowCatalog"}
FILENAME_CALLS = {
    "schema_enum",
    "schema_const",
    "schema_pattern",
    "schema_definitions",
    "schema_validator",
    "validate_wire",
}
DYNAMIC_KINDS = {
    ("apps/agent/combat_sound_content.py", "catalog"),
    ("apps/agent/world_row_catalog.py", "self.kind"),
}
SCHEMA_NAME = re.compile(r"[\w/-]+\.schema\.json")
QUOTED_SCHEMA = re.compile(r"""['"]([\w./-]+\.schema\.json)['"]""")
WIRE_IMPORT = re.compile(r"""['"]@divineruin/shared/wire/([\w-]+)['"]""")
TS_KIND = re.compile(r"\bvalidateContentRow(?:<[^;]+?>)?\(\s*([^,\n]+)", re.DOTALL)


def refs(value):
    if isinstance(value, dict):
        if "$ref" in value:
            yield value["$ref"]
        for child in value.values():
            yield from refs(child)
    elif isinstance(value, list):
        for child in value:
            yield from refs(child)


def schema_graph():
    documents = {
        SCHEMA_BASE + path.relative_to("schema").as_posix(): (
            path.as_posix(),
            json.loads(source_text(str(path))),
        )
        for path in sorted(Path("schema").rglob("*.json"))
    }
    graph = {}
    for uri, (path, document) in documents.items():
        base = document.get("$id", uri)
        graph[path] = set()
        for ref in refs(document):
            target, fragment = urldefrag(urljoin(base, ref))
            try:
                target_path, value = documents[target]
                if fragment:
                    if not fragment.startswith("/"):
                        raise ValueError(fragment)
                    for part in unquote(fragment)[1:].split("/"):
                        key = part.replace("~1", "/").replace("~0", "~")
                        value = value[int(key)] if isinstance(value, list) else value[key]
            except (KeyError, IndexError, TypeError, ValueError) as error:
                raise ValueError(f"{path}: dangling schema reference {ref}") from error
            graph[path].add(target_path)
    return graph


def reference_closure(graph, roots):
    seen = set()
    pending = set(roots)
    while pending:
        path = pending.pop()
        seen.add(path)
        pending.update(graph[path] - seen)
    return seen


def schema_path(filename):
    return "schema/" + filename.removeprefix("schema/")


def literal_string(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def python_schema_names(path):
    tree = source_ast(path)
    constants = {
        target.id: literal_string(statement.value)
        for statement in tree.body
        if isinstance(statement, (ast.Assign, ast.AnnAssign))
        for target in (statement.targets if isinstance(statement, ast.Assign) else [statement.target])
        if isinstance(target, ast.Name)
    }
    for node in ast.walk(tree):
        if (name := literal_string(node)) and SCHEMA_NAME.fullmatch(name):
            yield schema_path(name)
        if not isinstance(node, ast.Call):
            continue
        call = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
        if call == "check_vocabulary_keys":
            yield "schema/vocabulary.schema.json"
        if call in KIND_CALLS | FILENAME_CALLS:
            keyword = "kind" if call in KIND_CALLS else "filename"
            argument = (
                node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == keyword), None)
            )
            name = constants.get(argument.id) if isinstance(argument, ast.Name) else literal_string(argument)
            if name:
                yield schema_path(name + ".schema.json" if call in KIND_CALLS else name)
            elif "/tests/" not in path and (path, ast.unparse(argument) if argument else "") not in DYNAMIC_KINDS:
                raise ValueError(f"{path}:{node.lineno}: dynamic schema {keyword} in {call}")


def typescript_schema_names(path):
    source = source_text(path)
    for name in QUOTED_SCHEMA.findall(source):
        yield schema_path(name.split("/schema/")[-1])
    for name in WIRE_IMPORT.findall(source):
        yield schema_path(f"wire/{name}.schema.json")
    for argument in TS_KIND.findall(source):
        if re.fullmatch(r"""(["'])[\w/-]+\1""", argument.strip()):
            yield schema_path(argument.strip()[1:-1] + ".schema.json")
        elif not path.endswith("content-schema.ts") and ".test." not in path:
            raise ValueError(f"{path}: dynamic schema kind in validateContentRow: {argument}")


def catalog_schemas():
    for statement in source_ast(CATALOG_SOURCE).body:
        if (
            isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and statement.target.id == "WORLD_SCHEMAS"
        ):
            return {
                ast.literal_eval(key): schema_path(ast.literal_eval(value.elts[0]))
                for key, value in zip(statement.value.keys, statement.value.values, strict=True)
            }
    raise ValueError(f"{CATALOG_SOURCE}: missing WORLD_SCHEMAS")


def schema_assignments(tasks, inventory, content, e2e_sources):
    graph = schema_graph()
    catalogs = catalog_schemas()

    @cache
    def named(path):
        if path in {CATALOG_SOURCE, "apps/agent/world_schema.py"} or not Path(path).is_file():
            return set()
        if path.endswith(".py"):
            names = python_schema_names(path)
        elif path.endswith((".ts", ".tsx")):
            names = typescript_schema_names(path)
        else:
            return set()
        # Tests also contain diagnostic strings and deliberate missing filenames.
        return set(names) & graph.keys()

    selected = {}
    for task, meta in inventory.items():
        paths = set(tasks[task]["keyed"]) | {meta["path"]} | e2e_sources.get(task, set())
        roots = set().union(*(named(path) for path in paths))
        if task.startswith("agent-acceptance:"):
            # Session test bootstrap installs and validates events before collection.
            roots.update(named("apps/agent/event_rows.py"))
        roots.update(
            catalogs[Path(path).name]
            for path in content[task] | paths
            if Path(path).name in catalogs and path.startswith("games/")
        )
        selected[task] = reference_closure(graph, roots)

    # The content check reads every bound catalog, including those without a gameplay reader.
    seed_schemas = reference_closure(graph, catalogs.values())
    if missing := graph.keys() - set().union(seed_schemas, *selected.values()):
        raise ValueError(f"schemas without readers: {sorted(missing)}")
    for task in SEED_REPRESENTATIVES:
        selected[task].update(seed_schemas)
    return selected


def assign_schemas(tasks, inventory, content, e2e_sources, unkeyed):
    selected = schema_assignments(tasks, inventory, content, e2e_sources)
    for task, paths in selected.items():
        tasks[task]["inputs"] += sorted(paths - {entry for entry in tasks[task]["inputs"] if isinstance(entry, str)})
        tasks[task]["keyed"] += sorted((paths & unkeyed) - set(tasks[task]["keyed"]))


def audit_schemas(tasks, inventory, content, e2e_sources, unkeyed):
    for task, paths in schema_assignments(tasks, inventory, content, e2e_sources).items():
        for field, required in (("inputs", paths), ("keyed", paths & unkeyed)):
            if missing := required - {entry for entry in tasks[task][field] if isinstance(entry, str)}:
                raise ValueError(f"{task}: missing schema {field}: {sorted(missing)}")
