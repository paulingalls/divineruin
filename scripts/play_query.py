"""Run the play ledger reports documented in Milestone 17.5."""

import asyncio
import csv
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import asyncpg
from operator_database import admitted_database, database_mode

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "docs/milestones/17_live_world.md"
SQL_DIR = ROOT / "scripts/play_queries"
UNANSWERED = "Unanswered until the cost sprint"


@dataclass(frozen=True)
class Question:
    name: str
    parameter: str
    prompt: str
    report: str

    @property
    def sql_path(self) -> Path:
        return ROOT / self.report


def questions() -> dict[str, Question]:
    section = CATALOG.read_text().split("### Operator questions\n", 1)[1].split("\n### ", 1)[0]
    catalog: dict[str, Question] = {}
    for line in section.splitlines():
        if not line.startswith("| ") or line.startswith(("| Name ", "| ---")):
            continue
        question = Question(*(cell.strip() for cell in line.strip("|").split("|")))
        if question.name in catalog:
            raise ValueError(f"Duplicate query {question.name!r}")
        if question.report != UNANSWERED:
            expected = SQL_DIR / f"{question.name}.sql"
            if expected.parent != SQL_DIR or question.sql_path != expected:
                raise ValueError(f"Invalid SQL path for query {question.name!r}")
        catalog[question.name] = question
    if not catalog:
        raise ValueError("No operator questions in the milestone")
    return catalog


async def run_report(question: Question, parameters: list[str]) -> None:
    database_url, _ = admitted_database(database_mode(), action="query the play ledger")
    sql = question.sql_path.read_text()
    connection = await asyncpg.connect(database_url)
    try:
        async with connection.transaction(readonly=True):
            statement = await connection.prepare(sql)
            columns = [attribute.name for attribute in statement.get_attributes()]
            rows = await statement.fetch(*parameters)
    finally:
        await connection.close()
    table = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    table.writerow(columns)
    for row in rows:
        table.writerow(value.astimezone(UTC).isoformat() if isinstance(value, datetime) else value for value in row)


def main(args: list[str]) -> int:
    catalog = questions()
    if not args:
        table = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
        table.writerow(("Name", "Parameter", "Question", "SQL"))
        for entry in catalog.values():
            table.writerow((entry.name, entry.parameter, entry.prompt, entry.report))
        return 0

    name, *parameters = args
    question = catalog.get(name)
    error = None
    if question is None:
        error = f"Unknown query {name!r}"
    elif question.report == UNANSWERED:
        error = UNANSWERED
    elif len(parameters) != bool(question.parameter) or "" in parameters:
        suffix = f" <{question.parameter}>" if question.parameter else ""
        error = f"Usage: play:query {name}{suffix}"
    if error:
        print(error, file=sys.stderr)
        print(
            "Available queries: " + ", ".join(q.name for q in catalog.values() if q.report != UNANSWERED),
            file=sys.stderr,
        )
        return 2
    assert question is not None
    asyncio.run(run_report(question, parameters))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (asyncpg.PostgresError, OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))
