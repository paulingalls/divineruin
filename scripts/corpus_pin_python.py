"""Resolve catalog and expected-value expressions in Python test source."""

from __future__ import annotations

import ast
from pathlib import Path

_COLLECTION = (ast.List, ast.Set, ast.Tuple, ast.Dict)
_WALKS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_PROJECT = {
    "list",
    "tuple",
    "set",
    "frozenset",
    "dict",
    "sorted",
    "Counter",
    "enumerate",
    "zip",
    "map",
    "filter",
}
_READ = {"read_text", "read_bytes", "load", "loads", "values", "items", "keys"}
_CATALOG = {
    "get_archetypes",
    "list_archetypes",
    "list_spells",
    "list_items",
    "list_locations",
    "get_all_spells",
    "get_all_creatures",
    "get_all_gods",
    "get_all_archetypes",
}


def name(node: ast.AST | None) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def expression(node: ast.AST) -> str:
    rendered = ast.unparse(node)
    return rendered.splitlines()[0] if isinstance(node, ast.For) else rendered


def bindings(body: ast.AST) -> dict[str, ast.expr]:
    result = {}
    for node in ast.walk(body):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if name(target):
                    result[name(target)] = node.value
        if isinstance(node, ast.AnnAssign) and node.value is not None and name(node.target):
            result[name(node.target)] = node.value
    return result


class PythonCensus:
    def __init__(self, sources: dict[Path, str], data: dict[Path, object]) -> None:
        self.modules = {path: ast.parse(source, filename=str(path)) for path, source in sources.items()}
        self.data = data
        self.row_ids = {
            row[key]
            for path, rows in data.items()
            if path.parts[:3] == ("games", "divineruin", "content") and isinstance(rows, list)
            for row in rows
            if isinstance(row, dict)
            for key in ("id", "god_id", "character_id")
            if isinstance(row.get(key), str)
        }
        self.by_module = {path.stem: path for path in sources}
        self.globals = {
            path: bindings(
                ast.Module(
                    body=[node for node in module.body if isinstance(node, (ast.Assign, ast.AnnAssign))],
                    type_ignores=[],
                )
            )
            for path, module in self.modules.items()
        }
        self.functions = {
            path: {node.name: node for node in module.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
            for path, module in self.modules.items()
        }
        self.imports = {
            path: {
                alias.asname or alias.name: (
                    self.by_module[node.module.split(".")[-1]],
                    alias.name,
                )
                for node in ast.walk(module)
                if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[-1] in self.by_module
                for alias in node.names
            }
            for path, module in self.modules.items()
        }

    def reference(self, path: Path, local: dict[str, ast.expr], key: str) -> tuple[Path, ast.expr | None]:
        if key in local:
            return path, local[key]
        target, key = self.imports[path].get(key, (path, key))
        return target, self.globals[target].get(key)

    def origin(
        self,
        node: ast.AST | None,
        path: Path,
        local: dict[str, ast.expr],
        depth: int = 0,
    ) -> str:
        if node is None or depth >= 20:
            return ""

        def of(child: ast.AST | None) -> str:
            return self.origin(child, path, local, depth + 1)

        if isinstance(node, (ast.Name, ast.Attribute)):
            target, value = self.reference(path, local, name(node))
            if value is not None:
                return self.origin(value, target, local if target == path else {}, depth + 1)
            return self.return_origin(target, name(node), depth)
        if isinstance(node, _WALKS):
            return next((source for gen in node.generators if (source := of(gen.iter))), "")
        if isinstance(node, (ast.Await, ast.Starred)):
            return of(node.value)
        if isinstance(node, ast.BinOp):
            return of(node.left) or of(node.right)
        if isinstance(node, ast.Subscript):
            if isinstance(node.slice, ast.Slice):
                return of(node.value)
            return ""
        if not isinstance(node, ast.Call):
            return ""
        callee = name(node.func)
        if callee == "pack_file":
            return ast.unparse(node)
        if callee in _CATALOG:
            return ast.unparse(node)
        if callee in {"fetch", "fetchval", "fetchrow"} and node.args:
            sql = node.args[0]
            if isinstance(sql, ast.Constant) and isinstance(sql.value, str):
                lowered = sql.value.lower()
                if " where " not in lowered and any(
                    f"from {file.stem}" in lowered
                    for file in self.data
                    if file.parts[:3] == ("games", "divineruin", "content")
                ):
                    return sql.value
        if callee in _PROJECT | _READ | {"len", "parse_spell_row"}:
            sources = [of(arg) for arg in node.args]
            if isinstance(node.func, ast.Attribute):
                sources.append(of(node.func.value))
            return next((source for source in sources if source), "")
        target, key = self.imports[path].get(callee, (path, callee))
        function = self.functions[target].get(key)
        if function is None:
            return ""
        arguments = (
            dict(zip((arg.arg for arg in function.args.args), node.args, strict=False)) if target == path else {}
        )
        return self.return_origin(target, key, depth, arguments)

    def return_origin(
        self,
        path: Path,
        key: str,
        depth: int,
        arguments: dict[str, ast.expr] | None = None,
    ) -> str:
        target, key = self.imports[path].get(key, (path, key))
        function = self.functions[target].get(key)
        if function is None or depth >= 20:
            return ""
        local = bindings(function)
        local.update(arguments or {})
        return next(
            (
                source
                for node in ast.walk(function)
                if isinstance(node, ast.Return) and (source := self.origin(node.value, target, local, depth + 1))
            ),
            "",
        )

    def fixed(self, node: ast.AST, path: Path, local: dict[str, ast.expr], depth: int = 0) -> object:
        if depth >= 20:
            return None

        def of(child: ast.AST) -> object:
            return self.fixed(child, path, local, depth + 1)

        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, (ast.Name, ast.Attribute)):
            target, value = self.reference(path, local, name(node))
            return None if value is None else self.fixed(value, target, local if target == path else {}, depth + 1)
        if isinstance(node, _COLLECTION):
            if isinstance(node, ast.Dict):
                values = [of(key) for key in node.keys if key is not None]
            else:
                values = [of(value) for value in node.elts]
            return values if values and all(value is not None for value in values) else None
        if isinstance(node, ast.BinOp):
            left, right = of(node.left), of(node.right)
            return left + right if isinstance(left, list) and isinstance(right, list) else None
        if isinstance(node, ast.Call):
            callee = name(node.func)
            if callee in _PROJECT and node.args:
                return of(node.args[0])
            if isinstance(node.func, ast.Attribute) and callee in {
                "keys",
                "items",
                "values",
            }:
                value = of(node.func.value)
                return list(value) if isinstance(value, dict) else value
            if callee == "loads":
                filenames = {
                    str(value.value)
                    for value in ast.walk(node)
                    if isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                    and value.value.endswith(".json")
                }
                for file, value in self.data.items():
                    if "fixtures" in file.parts and file.name in filenames:
                        return value
        if isinstance(node, ast.Subscript):
            parent, key = of(node.value), of(node.slice)
            if isinstance(parent, dict) and isinstance(key, str):
                return parent.get(key)
        return None

    def comparison(self, node: ast.Compare, path: Path, local: dict[str, ast.expr]) -> tuple[str, str] | None:
        operands = [node.left, *node.comparators]
        for index, operand in enumerate(operands):
            source = self.origin(operand, path, local)
            if not source:
                continue
            for other_index, other in enumerate(operands):
                if index == other_index or self.origin(other, path, local):
                    continue
                fixed = self.fixed(other, path, local)
                if type(fixed) is int and fixed > 0:
                    return ("count/floor", source)
                if (
                    abs(index - other_index) == 1
                    and isinstance(node.ops[min(index, other_index)], (ast.Eq, ast.NotEq))
                    and isinstance(fixed, (list, dict))
                    and fixed
                    and all(isinstance(value, str) for value in fixed)
                ):
                    return ("roster", source)
        return None

    def scan(self) -> list[str]:
        pins = []
        for path, module in self.modules.items():
            if "tests" not in path.parts and not path.name.startswith("test_"):
                continue
            scope = {child: parent for parent in ast.walk(module) for child in ast.iter_child_nodes(parent)}
            locals_by_scope = {}
            for node in ast.walk(module):
                if not isinstance(node, (ast.Compare, ast.For, ast.Call)):
                    continue
                parent = scope.get(node)
                ancestors = []
                while parent is not None and not isinstance(parent, ast.Module):
                    ancestors.append(parent)
                    parent = scope.get(parent)
                owner = next(
                    (item for item in ancestors if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))),
                    module,
                )
                if owner not in locals_by_scope:
                    locals_by_scope[owner] = bindings(owner) if owner is not module else {}
                local = locals_by_scope[owner]
                result = None
                if isinstance(node, ast.Compare) and any(isinstance(item, ast.Assert) for item in ancestors):
                    result = self.comparison(node, path, local)
                if isinstance(node, ast.For):
                    fixed = self.fixed(node.iter, path, local)
                    if isinstance(fixed, list) and fixed and all(isinstance(value, str) for value in fixed):
                        key = name(node.target)
                        source = next(
                            (
                                origin
                                for child in ast.walk(node)
                                if isinstance(child, ast.Subscript)
                                and name(child.slice) == key
                                and (origin := self.origin(child.value, path, local))
                            ),
                            "",
                        )
                        if source:
                            result = ("literal iteration", source)
                if (
                    isinstance(node, ast.Call)
                    and name(node.func) == "parametrize"
                    and len(node.args) >= 2
                    and getattr(owner, "name", "").startswith(("test_every_", "test_all_", "test_catalog_"))
                ):
                    fixed = self.fixed(node.args[1], path, local)
                    if (
                        isinstance(fixed, list)
                        and fixed
                        and all(isinstance(value, str) and value in self.row_ids for value in fixed)
                    ):
                        result = ("literal parametrization", "shipped catalog ids")
                if result:
                    form, source = result
                    pins.append(f"{path}:{node.lineno}: {form}: {expression(node)} [{source}]")
        return pins
