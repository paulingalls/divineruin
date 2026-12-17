import shutil
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[1]


def scratch_agent_with_schemas(tmp_path: Path, *modules: str) -> Path:
    scratch_agent = tmp_path / "apps" / "agent"
    scratch_agent.mkdir(parents=True)
    for module in ("world_schema", *modules):
        shutil.copy2(AGENT_DIR / f"{module}.py", scratch_agent)
    shutil.copytree(AGENT_DIR.parents[1] / "schema", tmp_path / "schema")
    return scratch_agent
