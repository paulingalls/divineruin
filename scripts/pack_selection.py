"""Static, pre-import selection of the content pack for a Python test file."""

import ast
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path("apps/agent/tests")
ACCEPTANCE = TESTS / "acceptance"
FIXTURE = "games/fixture"
SHIPPED = "games/divineruin"
PACK_MARKS = {"pack_acceptance", "shipped_pack_pending"}
PAID_MARKS = {"real_llm", "openai_real_llm", "live_voice"}


def default_test_pack() -> str:
    return FIXTURE


def content_path(pack: str, name: str) -> str:
    return f"{pack}/content/{name}"


@cache
def file_marks(path: Path) -> frozenset[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    assignments = [
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "pytestmark"
    ]
    references = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == "pytestmark"]
    if len(assignments) != len(references) or len(assignments) > 1:
        raise ValueError(f"{path}: unsupported pytestmark assignment")
    names = set()
    if assignments:
        value = assignments[0].value
        markers = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
        for marker in markers:
            target = marker.func if isinstance(marker, ast.Call) else marker
            if not (
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Attribute)
                and target.value.attr == "mark"
                and isinstance(target.value.value, ast.Name)
                and target.value.value.id == "pytest"
            ):
                raise ValueError(f"{path}: unsupported pytestmark expression")
            if target.attr in PACK_MARKS and isinstance(marker, ast.Call):
                raise ValueError(f"{path}: pack markers take no arguments")
            names.add(target.attr)
        allowed = {id(marker) for marker in markers}
    else:
        allowed = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in PACK_MARKS and id(node) not in allowed:
            raise ValueError(f"{path}: pack markers belong only in module-level pytestmark")
        if isinstance(node, ast.ImportFrom) and any(alias.name in PACK_MARKS for alias in node.names):
            raise ValueError(f"{path}: pack marker aliases are unsupported")
    if names >= PACK_MARKS:
        raise ValueError(f"{path}: conflicting pack markers")
    return frozenset(names)


def file_pack(path: Path) -> str:
    return SHIPPED if file_marks(path) & PACK_MARKS else default_test_pack()


def test_files(directory: Path) -> list[Path]:
    return sorted(
        path
        for path in directory.rglob("test_*.py")
        if not any(part.startswith(".") for part in path.relative_to(directory).parts)
    )


def unit_batches() -> dict[str, list[str]]:
    batches: dict[str, list[str]] = {}
    for path in test_files(TESTS):
        if not path.is_relative_to(ACCEPTANCE):
            batches.setdefault(file_pack(path), []).append(path.relative_to("apps/agent").as_posix())
    return batches


def acceptance_template(pack: str) -> str:
    if pack == SHIPPED:
        return "proof_template"
    if pack == FIXTURE:
        return "proof_fixture_template"
    raise ValueError(f"unknown test pack: {pack}")
