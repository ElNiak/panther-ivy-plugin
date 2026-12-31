"""Parity: ``scope.py``'s iron-law card and ``.claude/rules/iron-laws.md`` must agree.

Since 2026-09-09 the card in ``hooks/scripts/workspace/scope.py`` is the **only**
delivery the four iron laws have during real Ivy work. ``iron-laws.md`` carries
``paths:`` globs, and plugin globs resolve **plugin-root-relative**, so its
``**/*.ivy`` fallback matches the three test fixtures inside the plugin and never
the 674 models in ``panther_ivy/protocol-testing/``. Measured by A/B that day, and
confirmed at the harness level by a contained ``claude -p`` probe which quoted the
card's text back verbatim after making zero file reads.

That makes drift between the two a **production defect, not a documentation nit**:
a law added to the rule but not to the card is enforced nowhere, and a law dropped
from the rule but left in the card cites a section that no longer exists.

Three files now instruct maintainers to edit the pair together --
``output-style.md``'s ``[ivy-laws]`` row, the ``_noop_with_laws`` docstring, and
the card's own closing sentence. Instructions to a maintainer are exactly what the
plugin already learned not to rely on (``agent-dispatch.md``: a caller-side
instruction "fired 6 times across a ~2.5 GB session corpus"). This test is the
enforcement.

The card is read with ``ast`` rather than imported, so no hook module side effects
run at collection time -- the same approach ``test_observability_write_discipline``
takes to the hook scripts.

The SessionStart primer in ``hooks/scripts/prompt/using-plugin.py`` is pinned the
same way, and for the same reason: it lists the four laws with a workflow label,
and it labelled two of them ``(verify)`` / ``(build)`` -- workflow names that no
longer exist -- through 20 deliveries in 14 sessions (hook-review map ticket 31).
The labels are pinned to each law's ``workflow=`` attribute so the rename that
workflow-navigation 01 will make to the workflow names carries both surfaces with
it instead of leaving them behind.

The primer's Workspace paragraph is pinned here too: it points at the call that
lists a workspace's groups and enumerates none, because a list written into a
constant is a copy of data the workspace owns.
"""

from __future__ import annotations

import ast
import pathlib
import re
import sys

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = pathlib.Path(__file__).parents[1]

sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
from lib.workflow_state.context import _KNOWN_WORKFLOWS  # noqa: E402
SCOPE_PY = PLUGIN_ROOT / "hooks" / "scripts" / "workspace" / "scope.py"
PRIMER_PY = PLUGIN_ROOT / "hooks" / "scripts" / "prompt" / "using-plugin.py"
IRON_LAWS_MD = PLUGIN_ROOT / ".claude" / "rules" / "iron-laws.md"

# `<iron-law name="NO_FIX_WITHOUT_VERIFY" workflow="refine" enforcement="...">`
_LAW_TAG_RE = re.compile(r'<iron-law\s+name="([A-Z][A-Z_]+)"')

# The same tag, with the `workflow=` attribute that gives each law its label.
_LAW_WORKFLOW_RE = re.compile(
    r'<iron-law\s+name="([A-Z][A-Z_]+)"\s+workflow="([^"]*)"'
)

# An UPPER_SNAKE token, which is the shape every law name takes. Tool names in the
# card (`ivy_verify`, `abstain_reason`) are lowercase and do not match; bare words
# like GAP, RFC and DEFERRED have no underscore and do not match either.
_LAW_SHAPED_RE = re.compile(r"\b[A-Z]{2,}(?:_[A-Z]+)+\b")


def _module_string_literal(path: pathlib.Path, name: str) -> str:
    """Return a module-level string constant, read statically.

    Args:
        path: The hook script to parse.
        name: The module-level variable holding the literal.

    Returns:
        The literal's value.

    Raises:
        AssertionError: When the name is absent or is no longer a plain
            string literal, since this reader cannot follow anything else.
    """
    tree = ast.parse(path.read_text())
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == name:
                value = node.value
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    return value.value
                raise AssertionError(
                    f"{name} is no longer a plain string literal; this test "
                    "reads it statically and must be updated alongside that change."
                )
    raise AssertionError(f"{name} not found in {path}")


def _card_text() -> str:
    """Return the ``_IRON_LAW_CARD`` string literal from ``scope.py``."""
    return _module_string_literal(SCOPE_PY, "_IRON_LAW_CARD")


def _primer_text() -> str:
    """Return the ``_PRIMER`` string literal from ``prompt/using-plugin.py``."""
    return _module_string_literal(PRIMER_PY, "_PRIMER")


def _declared_laws() -> set[str]:
    """Return the law names declared by ``<iron-law name=...>`` tags in the rule."""
    laws = set(_LAW_TAG_RE.findall(IRON_LAWS_MD.read_text()))
    assert laws, f"no <iron-law name=...> tags found in {IRON_LAWS_MD}"
    return laws


def _declared_law_labels() -> dict[str, str]:
    """Map each declared law to the workflow label both surfaces must show.

    A law bound to exactly one workflow is labelled with that workflow's
    name; a law bound to several (``STALENESS_RULE``) is labelled ``all``,
    which is how both the card and the primer already spell it.

    Returns:
        Law name -> expected parenthesised label.
    """
    labels: dict[str, str] = {}
    for law, workflows in _LAW_WORKFLOW_RE.findall(IRON_LAWS_MD.read_text()):
        names = [w.strip() for w in workflows.split(",") if w.strip()]
        assert names, (
            f'{law} declares an empty workflow="" attribute in '
            f"{IRON_LAWS_MD.name}; the label cannot be derived from it."
        )
        labels[law] = names[0] if len(names) == 1 else "all"
    assert set(labels) == _declared_laws(), (
        "every <iron-law> tag must carry a workflow= attribute; "
        f"{sorted(_declared_laws() - set(labels))} does not."
    )
    return labels


def _label_for(text: str, law: str) -> str | None:
    """Return the parenthesised label following ``law`` in ``text``.

    Handles both spellings in use: the card's bare ``NAME (label)`` and the
    primer's backticked ``` `NAME` (label) ```.

    Args:
        text: The card or primer body.
        law: The law name to look for.

    Returns:
        The label, or ``None`` when the law is absent or carries no label.
    """
    match = re.search(re.escape(law) + r"`?\s*\(([^)]*)\)", text)
    return match.group(1) if match else None


def test_every_declared_law_is_delivered_by_the_card():
    """A law in the rule but not the card is enforced nowhere in production.

    This is the direction that actually bites: adding a fifth iron law to
    iron-laws.md changes nothing at runtime unless the card carries it too,
    because the rule's own globs cannot reach a real model file.
    """
    card = _card_text()
    missing = sorted(law for law in _declared_laws() if law not in card)
    assert not missing, (
        f"{missing} declared in {IRON_LAWS_MD.name} but absent from _IRON_LAW_CARD "
        f"in {SCOPE_PY.name}. The card is the only delivery these laws have during "
        "real Ivy work, so a law missing from it is not enforced anywhere."
    )


def test_card_invents_no_law_the_rule_does_not_declare():
    """The reverse direction: the card must not cite a law the rule dropped.

    The card points readers at iron-laws.md for full text and worked examples,
    so a law named only in the card sends them to a section that is not there.
    """
    declared = _declared_laws()
    undeclared = sorted(set(_LAW_SHAPED_RE.findall(_card_text())) - declared)
    assert not undeclared, (
        f"_IRON_LAW_CARD names {undeclared}, which {IRON_LAWS_MD.name} does not "
        "declare via an <iron-law name=...> tag. The card directs readers there "
        "for full text, so every law it names must exist in the rule."
    )


def test_primer_labels_every_declared_law_with_its_workflow():
    """The SessionStart primer's labels must be the rule's ``workflow=`` values.

    The primer reaches the model on every session start, so a label naming a
    workflow the tools do not accept teaches the wrong name 20 times over
    before anyone reads the rule. Pinning it to the attribute means a
    workflow rename updates the primer or fails here.
    """
    primer = _primer_text()
    wrong: list[str] = []
    for law, expected in sorted(_declared_law_labels().items()):
        found = _label_for(primer, law)
        if found != expected:
            wrong.append(f"{law}: primer says ({found}), rule says ({expected})")
    assert not wrong, (
        "the SessionStart primer in "
        f"{PRIMER_PY.name} mislabels declared iron laws:\n  "
        + "\n  ".join(wrong)
        + f"\nThe label must be the law's workflow= attribute in {IRON_LAWS_MD.name}, "
        "or 'all' when it lists more than one workflow."
    )


def test_primer_routes_pass_only_through_known_workflows():
    """Each methodology line in the primer is a route through workflows.

    The primer reaches the model at every session start. A route that names a
    step the value set does not hold teaches a workflow the tools warn about.
    """
    routes = [line for line in _primer_text().splitlines() if "\u2192" in line]
    assert routes, "the primer no longer carries a methodology route"
    wrong: list[str] = []
    for line in routes:
        parts = line.split("\u2192")
        steps = [re.findall(r"[a-z]+", parts[0])[-1]]
        steps += [re.findall(r"[a-z]+", part)[0] for part in parts[1:]]
        wrong += [f"{step!r} in {line.strip()!r}" for step in steps if step not in _KNOWN_WORKFLOWS]
    assert not wrong, (
        "the SessionStart primer routes through a name that is no workflow:\n  "
        + "\n  ".join(wrong)
        + f"\nKnown workflows: {sorted(_KNOWN_WORKFLOWS)}"
    )


def _primer_workspace_section() -> str:
    """Return the primer's ``## Workspace`` section, its heading excluded."""
    primer = _primer_text()
    assert "## Workspace\n" in primer, "the primer no longer has a Workspace section"
    return primer.split("## Workspace\n", 1)[1].split("\n## ", 1)[0]


def _groups_clause(section: str) -> str:
    """Return what a section says about groups.

    Args:
        section: The text to read.

    Returns:
        What follows the first "groups", up to the full stop that ends its
        sentence, or an empty string when the section does not mention groups.
    """
    if "groups" not in section:
        return ""
    return section.split("groups", 1)[1].split(".", 1)[0]


def test_primer_points_at_the_call_that_lists_workspace_groups():
    """The primer says how to list a workspace's groups: by the call that does it.

    Groups are data of the workspace at hand, and the primer is a constant that
    reaches every session whatever its workspace, so the call is the one answer
    that is right everywhere.
    """
    section = _primer_workspace_section()
    assert "groups" in section, (
        "the primer's Workspace section no longer says how to find a "
        f"workspace's groups:\n{section}"
    )
    clause = _groups_clause(section)
    assert 'ivy_workspace(action="list")' in clause, (
        "the primer mentions workspace groups without the call that lists "
        f"them: {clause!r}"
    )


def test_primer_enumerates_no_workspace_group():
    """A list of groups written into the primer is a copy that drifts."""
    clause = _groups_clause(_primer_workspace_section())
    assert "," not in clause, (
        f"the primer enumerates workspace groups again: {clause!r}"
    )


def test_law_workflow_attributes_name_known_workflows():
    """A law's ``workflow=`` attribute is where its label comes from.

    The card and the primer are pinned to the attribute, so an attribute that
    names no workflow would carry a dead label to both.
    """
    wrong: list[str] = []
    for law, workflows in _LAW_WORKFLOW_RE.findall(IRON_LAWS_MD.read_text()):
        names = [w.strip() for w in workflows.split(",") if w.strip()]
        wrong += [f"{law}: {name!r}" for name in names if name not in _KNOWN_WORKFLOWS]
    assert not wrong, (
        f"{IRON_LAWS_MD.name} binds a law to a name that is no workflow:\n  "
        + "\n  ".join(wrong)
    )


def test_card_labels_every_declared_law_with_its_workflow():
    """The same assertion for the card, which is the laws' only live delivery."""
    card = _card_text()
    wrong: list[str] = []
    for law, expected in sorted(_declared_law_labels().items()):
        found = _label_for(card, law)
        if found != expected:
            wrong.append(f"{law}: card says ({found}), rule says ({expected})")
    assert not wrong, (
        f"_IRON_LAW_CARD in {SCOPE_PY.name} mislabels declared iron laws:\n  "
        + "\n  ".join(wrong)
        + f"\nThe label must be the law's workflow= attribute in {IRON_LAWS_MD.name}, "
        "or 'all' when it lists more than one workflow."
    )


def test_summary_table_lists_every_declared_law():
    """The human-facing summary table must not drift from the tags below it.

    Caught a real defect on first run: the table row read ``STALENESS RULE``
    with a space while every other occurrence, the tag included, uses
    ``STALENESS_RULE``.
    """
    text = IRON_LAWS_MD.read_text()
    table = "\n".join(ln for ln in text.splitlines() if ln.lstrip().startswith("|"))
    missing = sorted(law for law in _declared_laws() if law not in table)
    assert not missing, (
        f"{missing} declared by an <iron-law name=...> tag but absent from the "
        f"summary table in {IRON_LAWS_MD.name} (note: an underscore-for-space "
        "typo reads as absent here, which is the point)."
    )
