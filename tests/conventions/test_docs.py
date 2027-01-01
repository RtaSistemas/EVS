"""
The guides (README.md and docs/*.md) that the user reads.

English in the style of ASD-STE100: short sentences, without ambiguous words. The official
dictionary is not checked word by word. The links, pictures, configuration keys, and steps in them
must exist.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# Records (decisions and evidence): longer sentences are permitted; the links are checked.
INTERNAL = {"DECISIONS.md", "EVIDENCE.md"}
GUIDES = [
    ROOT / "README.md",
    *(p for p in sorted((ROOT / "docs").glob("*.md")) if p.name not in INTERNAL),
]
RECORDS = [
    *(ROOT / "docs" / name for name in sorted(INTERNAL)),
    *(ROOT / name for name in ("CHANGELOG.md", "CLAUDE.md", "CONTRIBUTING.md")),
    *sorted((ROOT / "docs/work-orders").glob("*.md")),
]
MAX_WORDS = 25  # STE: 25 in a description (20 in an instruction)
BANNED = re.compile(
    r"\b(\w+n't|it's|you're|don't|should|please|e\.g\.|i\.e\.|etc\.|via|utilize|in order to)\b",
    re.IGNORECASE,
)


def _prose(path: Path) -> str:
    return re.sub(r"```.*?```", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)


def _sentences(text: str) -> list[str]:
    """The sentences of each line: paragraphs, list items, and table cells."""
    found = []
    for line in text.splitlines():
        if re.fullmatch(r"[\s|:\-]*", line) or "img.shields" in line or line.startswith("[!["):
            continue
        for cell in re.split(r"(?<!\\)\|", line):
            plain = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", cell)
            plain = re.sub(r"`[^`]*`", "code", plain).replace("**", "")
            found += re.split(r"(?<=[.!?:;])\s+", re.sub(r"^[\s>#*\-\d.]+", "", plain))
    return found


def _anchor(heading: str) -> str:
    plain = re.sub(r"[`*]", "", heading).strip().lower()
    return re.sub(r"[^\w\- ]", "", plain).replace(" ", "-")


def _anchors(path: Path) -> set[str]:
    return {_anchor(h) for h in re.findall(r"(?m)^#{1,6} (.+)$", _prose(path))}


@pytest.mark.parametrize("path", GUIDES, ids=lambda p: p.name)
def test_sentences_are_short_and_plain(path: Path) -> None:
    sentences = _sentences(_prose(path))
    long = [s for s in sentences if len(re.findall(r"[\w'’\-/.]+", s)) > MAX_WORDS]
    assert not long, "long sentences:\n" + "\n".join(long)
    banned = [s for s in sentences if BANNED.search(s)]
    assert not banned, "words that are not in STE:\n" + "\n".join(banned)


@pytest.mark.parametrize("path", [*GUIDES, *RECORDS], ids=lambda p: p.name)
def test_links_and_pictures_exist(path: Path) -> None:
    broken = []
    for target in re.findall(r"\]\(([^)\s]+)\)", _prose(path)):
        if re.match(r"https?:", target):
            continue
        name, _, anchor = target.partition("#")
        file = (path.parent / name).resolve() if name else path
        if not file.exists() or (anchor and anchor not in _anchors(file)):
            broken.append(target)
    assert not broken, f"{path.name}: {broken}"


def test_every_guide_and_picture_is_used() -> None:
    """Nobody finds a guide without a link in the README; an unused picture only makes the
    repository larger."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert not [p.name for p in GUIDES[1:] if f"docs/{p.name}" not in readme]
    text = "".join(p.read_text(encoding="utf-8") for p in GUIDES)
    assert not [p.name for p in (ROOT / "docs/images").iterdir() if p.name not in text]


def test_settings_named_in_the_guides_exist() -> None:
    """A key with a new name does not stay with the old one in a guide."""
    from emupipeline.core.config_schema import ConfigSchema

    sections = ConfigSchema.model_fields
    wrong = []
    for path in GUIDES:
        for key in re.findall(r"`([a-z_]+(?:\.[a-z_<>]+)+)(?:[=:][^`]*)?`", _prose(path)):
            parts = key.split(".")
            if parts[0] not in sections:
                continue
            fields = sections
            for part in parts:
                if part not in fields:
                    wrong.append(f"{path.name}: {key}")
                    break
                fields = getattr(fields[part].annotation, "model_fields", None)
                if fields is None:  # a value, or a free dictionary
                    break
    assert not wrong, wrong


def test_steps_table_is_the_registry() -> None:
    from emupipeline.core.registry import autodiscover, get_all_steps

    autodiscover()
    text = (ROOT / "docs" / "steps.md").read_text(encoding="utf-8")
    table = set(re.findall(r"(?m)^\| \[[^\]]+\]\([^)]+\) \| `(\w+)` \| (Yes|No) \|", text))
    steps = {
        (s.meta.id, "Yes" if s.meta.pipeline_order < 999 else "No")
        for s in get_all_steps().values()
    }
    assert table == steps
