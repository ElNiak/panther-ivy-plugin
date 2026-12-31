"""Names written in the plugin's prose must resolve to something on disk.

Counts were pinned long before names were, and the names rotted underneath them:
the root README told users to run `/nct-check` and `/nct-model-info` while its
own counts stayed green, and ten sites across `skills/` named the four
`cross-cutting-*` skills that `skills/README.md:85-93` records as graduated away.
A count survives a rename; that is exactly why counting never caught one.

None of those was runtime-fatal — every `Skill(skill=...)` and
`Agent(subagent_type=...)` target in the plugin resolves, and the rotted names
were all bare prose. But prose in this plugin is instruction: a model told to
consult `cross-cutting-completion-gate` cannot, and improvises instead. That is
the failure this guards.

Scope is every doc surface a model reads — the two READMEs, `skills/`, and
`.claude/rules/` — because the previously unguarded surfaces were the stale ones,
and the user guide in `docs/`, whose reader types the names it gives.

Two checks, deliberately different in kind:

- **Name-shaped tokens** are resolved against disk. A token matching one of the
  plugin's naming conventions IS a claim that a concretely-named artifact
  exists, so it can be checked mechanically and needs no maintenance.
- **A retired-name denylist** covers renames whose old form matches no
  convention (`methodology-reference`, the `cross-cutting-*` four). It names the
  replacement in the failure message. Add a row when you rename again.

The patterns are narrow on purpose. A bare ``/(\\w+)`` would match every URL path
in the file, and a guard that cries wolf gets loosened and then ignored.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
REPO_README = PLUGIN_ROOT.parent.parent / "README.md"

# Historical trees hold ~45 stale SKILL.md files; a naive rglob hits them all.
_SKIP_PARTS = {".backup", "node_modules", ".git", ".harness-audit", "__pycache__"}

# (regex capturing the name, directory it must exist in, suffix or "" for dirs)
_NAME_PATTERNS = {
    "command": (re.compile(r"/(nct-[a-z0-9-]+|[a-z]+-workspace)\b"), "commands", ".md"),
    "specialist agent": (re.compile(r"\b(ivy-[a-z]+-agent)\b"), "agents", ".md"),
    "gate critic": (re.compile(r"\b(g-[a-z]+-critic)\b"), "agents", ".md"),
    "ops-skill": (re.compile(r"\b([a-z-]+-ops)\b"), "skills", ""),
}

# English that happens to match a name pattern. `no-ops` is the plural of the
# hook vocabulary's "no-op" and appears throughout the rules; `non-ops` is the
# adjective in "non-ops skill", meaning a skill that is not one of the six
# ops-skills. Neither is a skill name.
# Keep this list short -- every entry is a hole in the guard, so prefer
# tightening a pattern over adding a word.
_NOT_NAMES = {"no-ops", "non-ops"}

_RETIRED_NAMES = {
    "methodology-reference": "methodology",
    "ivy-writing-guide": "ivy-syntax",
    "knowledge-verification-failures": "verification-failures",
    "ivy-error-patterns": "verification-failures",
    # The four graduated in F.1 (skills/README.md:85-93). The glob form
    # `cross-cutting-*` is NOT listed, so the README paragraph that documents
    # the graduation stays legal.
    "cross-cutting-completion-gate": "skills/ivy/references/completion-gate.md",
    "cross-cutting-parallel-dispatch": "skills/ivy/references/parallel-dispatch.md",
    "cross-cutting-knowledge-capture": "the g-knowledge-critic agent (G6)",
    "cross-cutting-reflection-patterns": "nothing — inlined into agent bodies",
}

# reference-drift is the plugin's own drift auditor, so its body necessarily
# contains specimens: a `foo-agent` worked example and the literal regex
# `Agent\(subagent_type="[^"]+"`. Excluding the file is right — excluding it
# silently would not be, hence this note.
_SPECIMEN_FILES = {"skills/reference-drift/SKILL.md"}


def _doc_files():
    """Yield (label, path) for every prose surface a model reads.

    `hooks/` is in scope, and its `*.py` files with it. That is not scope creep:
    a hook's model-facing text lives in Python string literals, not in markdown,
    and leaving it out is precisely why three nonexistent slash commands
    (`/nct-check`, `/nct-compile`, `/nct-model-info`) survived inside a table
    that `pretooluse/block-direct-ivy.py` emits straight into the model's
    context. A name a model is told to use is instruction wherever it is stored;
    the file extension is not the boundary. Same widening, same reason, as
    `test_documented_tool_params.py`'s extension to `.py`.
    """
    yield "README.md", REPO_README
    yield "plugins/panther-ivy-plugin/README.md", PLUGIN_ROOT / "README.md"
    surfaces = (
        ("skills", "*.md"),
        (".claude/rules", "*.md"),
        ("commands", "*.md"),
        ("agents", "*.md"),
        ("hooks", "*.md"),
        ("hooks", "*.py"),
        ("docs", "*.md"),
    )
    seen = set()
    for subdir, glob in surfaces:
        for path in sorted((PLUGIN_ROOT / subdir).rglob(glob)):
            if any(part in _SKIP_PARTS for part in path.parts):
                continue
            rel = path.relative_to(PLUGIN_ROOT).as_posix()
            if rel in _SPECIMEN_FILES or rel in seen:
                continue
            seen.add(rel)
            yield rel, path


def _existing(directory: str, suffix: str) -> set[str]:
    root = PLUGIN_ROOT / directory
    if suffix:
        return {p.stem for p in root.glob(f"*{suffix}")}
    return {p.name for p in root.iterdir() if p.is_dir()}


@pytest.mark.parametrize("kind", sorted(_NAME_PATTERNS))
def test_named_artifacts_exist(kind: str) -> None:
    pattern, directory, suffix = _NAME_PATTERNS[kind]
    existing = _existing(directory, suffix)

    missing = []
    for label, path in _doc_files():
        text = path.read_text(encoding="utf-8")
        for name in sorted(set(pattern.findall(text))):
            if name in _NOT_NAMES or name in existing:
                continue
            missing.append(f"{label}: {kind} '{name}' has no file in {directory}/")

    assert not missing, (
        "prose names an artifact that does not exist:\n  " + "\n  ".join(missing)
    )


def test_retired_names_are_not_used() -> None:
    """Renames whose old form matches no naming convention."""
    offenders = []
    for label, path in _doc_files():
        text = path.read_text(encoding="utf-8")
        for old, new in sorted(_RETIRED_NAMES.items()):
            if old in text:
                offenders.append(f"{label}: '{old}' -> use {new}")
    assert not offenders, (
        "prose uses a retired name:\n  " + "\n  ".join(offenders)
    )


def test_the_specimen_exclusion_is_still_needed() -> None:
    """Guard the exclusion, so it cannot quietly outlive its reason.

    An exclusion nobody rechecks is how a real defect hides. If reference-drift
    stops carrying specimens, this fails and the exclusion should be deleted.
    """
    for rel in _SPECIMEN_FILES:
        path = PLUGIN_ROOT / rel
        assert path.exists(), f"{rel} is excluded but does not exist"
        text = path.read_text(encoding="utf-8")
        assert "foo-agent" in text or "subagent_type=" in text, (
            f"{rel} no longer contains naming specimens; drop it from "
            "_SPECIMEN_FILES so it is checked like every other file"
        )
