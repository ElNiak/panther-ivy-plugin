"""Tripwire: only the resolver may read ``IVY_WORKSPACE_ROOT``.

Claude Code sources ``$CLAUDE_ENV_FILE`` before Bash *tool* commands
only, so a hook subprocess never receives ``IVY_WORKSPACE_ROOT``. Every
hook-side reader of that variable is therefore dead code that silently
resolves to a fallback. ``lib/workspace_root.py`` is the one place
allowed to consult it (it is the documented override for tests and for
Bash-launched scripts); everything else calls
``launcher_workspace_root()``.

``_KNOWN_OFFENDERS`` was a shrinking ratchet over the readers that
remained after slice B1a; B1c emptied it to ``{}``. It still fails in
BOTH directions -- an added read and a removed-but-not-delisted read both
break the test -- so a future regression must be edited back in by hand,
the same way B1b and B1c shrank it.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent

_ENV_VAR = "IVY_WORKSPACE_ROOT"

# The single module allowed to read the variable. Excluded by the scanner
# itself so a fixture tree can prove the exemption is path-based.
_RESOLVER_MODULE = "hooks/scripts/lib/workspace_root.py"

# Trees a hook process actually executes from.
_SCAN_SUBTREES = ("hooks/scripts", "scripts")

# Readers left after B1a, plugin-relative path -> exact count. B1b removed
# the statusline pair; B1c removed the rest (scope.py, indexing-ready.py,
# indexing-wait.py, observe.py) -- every hook-side reader now goes through
# lib.workspace_root.launcher_workspace_root(). Empty, not deleted: the
# ratchet logic and its "stale entry" direction stay live for any future
# regression.
_KNOWN_OFFENDERS: dict[str, int] = {}


def _is_env_var(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value == _ENV_VAR


def _count_reads_in_module(tree: ast.Module) -> int:
    """Count reads of ``IVY_WORKSPACE_ROOT`` in one parsed module.

    Recognises the variable reached through any local binding of ``os``
    or ``os.environ``: ``import os [as X]`` makes ``X.environ.get(...)``,
    ``X.environ[...]`` and ``X.getenv(...)`` equivalent, and ``from os
    import environ [as E]`` / ``from os import getenv [as G]`` make
    ``E.get(...)``, ``E[...]`` and ``G(...)`` equivalent.

    Only names bound by an ``import`` statement are recognised, and only a
    literal ``"IVY_WORKSPACE_ROOT"`` argument counts. Three shapes are
    therefore invisible, and a file whose only read has one of them gets a
    false green from the ratchet:

    * a local rebinding -- ``env = os.environ`` then ``env.get(...)``;
    * ``import os.path`` (which binds ``os`` but is not matched here);
    * a key arriving through a variable, as in
      ``for var in (...): os.environ.get(var)``
      at ``hooks/scripts/cleanup/stale-pids.py``.

    A dict *key* spelled ``"IVY_WORKSPACE_ROOT"`` is a write and is never
    counted: the scanner only inspects calls and subscripts.
    """
    os_aliases = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.name == "os"
    }
    environ_names = set()
    getenv_names = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.module != "os":
            continue
        for alias in node.names:
            if alias.name == "environ":
                environ_names.add(alias.asname or alias.name)
            elif alias.name == "getenv":
                getenv_names.add(alias.asname or alias.name)

    def _is_os_environ(node: ast.expr) -> bool:
        if isinstance(node, ast.Name):
            return node.id in environ_names
        return (
            isinstance(node, ast.Attribute)
            and node.attr == "environ"
            and isinstance(node.value, ast.Name)
            and node.value.id in os_aliases
        )

    count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript):
            if _is_os_environ(node.value) and _is_env_var(node.slice):
                count += 1
            continue
        if not isinstance(node, ast.Call):
            continue
        first = node.args[0] if node.args else None
        if not _is_env_var(first):
            continue
        fn = node.func
        if (
            isinstance(fn, ast.Attribute)
            and fn.attr == "get"
            and _is_os_environ(fn.value)
        ):
            count += 1
        elif (
            isinstance(fn, ast.Attribute)
            and fn.attr == "getenv"
            and isinstance(fn.value, ast.Name)
            and fn.value.id in os_aliases
        ):
            count += 1
        elif isinstance(fn, ast.Name) and fn.id in getenv_names:
            count += 1
    return count


def scan_workspace_root_reads(scan_root: Path) -> dict[str, int]:
    """Count ``IVY_WORKSPACE_ROOT`` reads per file under ``scan_root``.

    Args:
        scan_root: Plugin root. Its ``hooks/scripts/`` and ``scripts/``
            subtrees are walked; anything else is ignored.

    Returns:
        Mapping of POSIX path relative to ``scan_root`` to read count, for
        files with at least one read. ``hooks/scripts/lib/workspace_root.py``
        -- the one permitted reader -- is never present.
    """
    counts: dict[str, int] = {}
    for subtree in _SCAN_SUBTREES:
        for path in sorted((scan_root / subtree).rglob("*.py")):
            rel = path.relative_to(scan_root).as_posix()
            if rel == _RESOLVER_MODULE:
                continue
            count = _count_reads_in_module(ast.parse(path.read_text()))
            if count:
                counts[rel] = count
    return counts


def test_workspace_root_env_var_read_only_by_the_resolver():
    counts = scan_workspace_root_reads(PLUGIN_ROOT)
    drifted = {
        rel: (count, _KNOWN_OFFENDERS.get(rel, 0))
        for rel, count in counts.items()
        if count != _KNOWN_OFFENDERS.get(rel, 0)
    }
    stale = sorted(set(_KNOWN_OFFENDERS) - set(counts))
    assert not drifted, (
        f"{_ENV_VAR} read count changed (file: found vs allowed): {drifted}. "
        "Route the read through lib.workspace_root.launcher_workspace_root, "
        "or lower the entry in _KNOWN_OFFENDERS."
    )
    assert not stale, (
        f"_KNOWN_OFFENDERS lists files that no longer read {_ENV_VAR}: {stale}. "
        "Delete those entries -- the ratchet does not tighten itself."
    )


_FIXTURE_MODULES = {
    "hooks/scripts/plain.py": 'import os\nos.environ.get("IVY_WORKSPACE_ROOT", "")\n',
    "hooks/scripts/module_alias.py": (
        "import os as o\n"
        'o.getenv("IVY_WORKSPACE_ROOT")\n'
        'o.environ["IVY_WORKSPACE_ROOT"]\n'
    ),
    "hooks/scripts/from_environ.py": (
        "from os import environ\n"
        'environ.get("IVY_WORKSPACE_ROOT")\nenviron["IVY_WORKSPACE_ROOT"]\n'
    ),
    "hooks/scripts/getenv_alias.py": (
        'from os import getenv as ge\nge("IVY_WORKSPACE_ROOT")\n'
    ),
    "hooks/scripts/dict_key.py": 'env = {"IVY_WORKSPACE_ROOT": "/somewhere"}\n',
    "hooks/scripts/other_var.py": 'import os\nos.environ.get("IVY_LSP_WORKSPACE")\n',
    "hooks/scripts/lib/workspace_root.py": (
        'import os\nos.environ.get("IVY_WORKSPACE_ROOT", "")\n'
    ),
    "scripts/in_scripts_tree.py": 'import os\nos.environ.get("IVY_WORKSPACE_ROOT")\n',
    "tests/outside_the_scan.py": 'import os\nos.environ.get("IVY_WORKSPACE_ROOT")\n',
}


def test_scanner_catches_every_alias_form_and_ignores_writes(tmp_path):
    for rel, source in _FIXTURE_MODULES.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)

    assert scan_workspace_root_reads(tmp_path) == {
        "hooks/scripts/plain.py": 1,
        "hooks/scripts/module_alias.py": 2,
        "hooks/scripts/from_environ.py": 2,
        "hooks/scripts/getenv_alias.py": 1,
        "scripts/in_scripts_tree.py": 1,
    }
