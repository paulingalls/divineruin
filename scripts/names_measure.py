"""Print how far the pack is from every name being easy to say and hear."""

import json
import re
import subprocess

from game_pack import ROOT

RETIRED = re.compile(
    r"zhael|aelora|vaelti|drathi|thornveld|thyra_thornwall|mawling|veilrender|wyrm|treant|hollowmoth|beastcaller",
    re.IGNORECASE,
)
# Records of what happened keep the names of their time; this file spells them to look for them.
HISTORY = (
    "CHANGELOG.md",
    "changes/",
    "scripts/migrations/",
    ".xp/",
    "docs/milestones/audit/",
    "docs/decisions/",
    "docs/research/",
    "scripts/names_measure.py",
)
PASS_RATE = 5 / 6
MIN_CLIPS = 6


def passed(row: dict) -> bool:
    hits, clips = row.get("heard", (0, 0))
    return clips >= MIN_CLIPS and hits / clips >= PASS_RATE


def git_files(*command: str, empty_ok: bool = False) -> set[str]:
    run = subprocess.run(["git", *command], check=False, cwd=ROOT, capture_output=True, text=True)
    # git grep exits 1 when nothing matches.
    if run.returncode and not (empty_ok and run.returncode == 1 and not run.stderr):
        raise RuntimeError(f"git {command[0]} failed: {run.stderr.strip()}")
    return {f for f in run.stdout.split("\0") if f and not f.startswith(HISTORY)}


def retired_files() -> int:
    files = git_files("ls-files", "-z")
    if not files:
        raise RuntimeError("git listed no files")
    in_text = git_files("grep", "-zliE", RETIRED.pattern, empty_ok=True)
    return len(in_text | {f for f in files if RETIRED.search(f)})


def untested_names() -> int:
    for pack in ("divineruin", "fixture"):
        row = json.loads((ROOT / "games" / pack / "content/prompt_world.json").read_text())
        names = row.get("names") or [{"name": name} for name in row["spoken_names"]]
        if not names:
            raise RuntimeError(f"{pack} lists no names")
        if pack == "divineruin":
            untested = sum(not passed(name) for name in names)
    return untested


if __name__ == "__main__":
    retired, untested = retired_files(), untested_names()
    print(f"distance={retired + untested} retired={retired} untested={untested}")
