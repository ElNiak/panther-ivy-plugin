"""The session-start card's ``.ivy`` count: bounded, and by the startup wait's rule.

``workspace/detect.py`` prints `` | Models: N .ivy files`` for a PANTHER tree.
The count comes from ``lib.freshness.count_ivy_files``, the walk the startup
wait's ``(N .ivy files)`` suffix already used: it stops at a wall-clock budget,
because a hook cannot report its own timeout, and it skips dot-directories and
``__pycache__``. A walk the budget cut short reads ``N+``.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
DETECT = PLUGIN_ROOT / "hooks" / "scripts" / "workspace" / "detect.py"
SESSION_ID = "card-ivy-count-test"

_MODELS = ("minip/a.ivy", "minip/b.ivy", "minip/sub/c.ivy")
_NOISE = ("minip/.hidden/d.ivy", "minip/__pycache__/e.ivy")


def _load_detect():
    spec = importlib.util.spec_from_file_location("workspace_detect_ivy_count", DETECT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _seed(proto: Path, files) -> Path:
    for rel in files:
        target = proto / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("#lang ivy1.7\n")
    proto.mkdir(parents=True, exist_ok=True)
    return proto


def test_the_card_counts_neither_dot_directories_nor_pycache(run_hook, tmp_path):
    """The delivered card, end to end: three models, two files that are none."""
    workspace = (
        tmp_path / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
    )
    _seed(workspace / "protocol-testing", _MODELS + _NOISE)

    out = run_hook(DETECT, {"session_id": SESSION_ID}, cwd=tmp_path)

    context = out.get("hookSpecificOutput", {}).get("additionalContext", "")
    assert context.startswith("[ivy-workspace] Detected PANTHER project at:"), context
    assert "| Models: 3 .ivy files." in context, context


def test_a_whole_walk_carries_no_plus(tmp_path):
    """A walk that finished inside its budget gives the exact count, unmarked."""
    mod = _load_detect()
    proto = _seed(tmp_path / "protocol-testing", _MODELS)
    assert mod._models_clause(proto) == " | Models: 3 .ivy files"


def test_a_walk_the_budget_cut_short_reads_a_plus(tmp_path, monkeypatch):
    """A spent budget stops the walk at once; the count is a lower bound."""
    mod = _load_detect()
    proto = _seed(tmp_path / "protocol-testing", _MODELS)
    # The globals the hook's own binding reads: another test file may have
    # reloaded ``lib.*`` since, so ``sys.modules`` can hold a newer copy.
    monkeypatch.setitem(mod.count_ivy_files.__globals__, "IVY_COUNT_BUDGET_S", 0.0)
    assert mod._models_clause(proto) == " | Models: 0+ .ivy files"
