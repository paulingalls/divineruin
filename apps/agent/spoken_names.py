"""Build an Inworld pronunciation formatter from admitted pack names."""

import re
from collections.abc import Callable, Iterable, Mapping


def build_pronunciation_formatter(rows: Iterable[Mapping[str, str]]) -> Callable[[str], str]:
    replacements = {row["name"]: f"/{row['ipa']}/" if "ipa" in row else row["name"] for row in rows}
    if not replacements:
        return str

    # A longer name without IPA still owns its entire span.
    names = "|".join(re.escape(name) for name in sorted(replacements, key=len, reverse=True))
    pattern = re.compile(rf"\[[^\[\]]*\]|(?<!\w)(?:{names})(?!\w)")

    def format_text(text: str) -> str:
        return pattern.sub(lambda match: replacements.get(match[0], match[0]), text)

    return format_text
