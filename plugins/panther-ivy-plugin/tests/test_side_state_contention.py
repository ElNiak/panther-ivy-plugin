"""Every kind under real multi-process contention: the count survives exactly.

Hooks are separate processes and flock is per open file description, so the
faithful test is subprocesses, not threads. Eight workers x M writes per kind.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_HOOK_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1] / "hooks" / "scripts")
if _HOOK_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)

from lib.side_state import (  # noqa: E402
    DISPATCH_REGISTRY,
    GATE_TALLY,
    HOOK_DEDUP,
    HOOK_EVENTS,
    INDEXING_DENY,
    SESSION_ACTIVITY,
    side_state,
)

WORKERS = 8
M = 100
PAYLOAD = {"session_id": "contend"}

_PRELUDE = (
    "import sys; sys.path.insert(0, sys.argv[1]);"
    "from lib.side_state import *;"
    "st = side_state({'session_id': 'contend'}); i = int(sys.argv[2]); M = int(sys.argv[3]);"
)

_BODIES = {
    "counter": "[st.increment(INDEXING_DENY) for _ in range(M)]",
    "document": (
        "[st.update(HOOK_DEDUP, lambda d, i=i, m=m: {**(d or {}), f'p{i}': m, 'total': (d or {}).get('total', 0) + 1})"
        " for m in range(M)]"
    ),
    "tally": "[st.append(GATE_TALLY, 'g0', f'{i}:{m}') for m in range(M)]",
    "append_log": "[st.append_record(HOOK_EVENTS, {'w': i, 'm': m}) for m in range(M)]",
    "keyed_set": "[st.update(DISPATCH_REGISTRY, lambda _v, m=m: str(m), key=f'w{i}') for m in range(M)]",
    "flag": "[st.touch(SESSION_ACTIVITY) for _ in range(M)]",
}


def _run_workers(kind: str) -> None:
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _PRELUDE + _BODIES[kind], _HOOK_SCRIPTS_DIR, str(i), str(M)],
            env=dict(os.environ),
        )
        for i in range(WORKERS)
    ]
    for proc in procs:
        assert proc.wait(timeout=120) == 0


def test_counter():
    _run_workers("counter")
    assert side_state(PAYLOAD).read(INDEXING_DENY) == WORKERS * M


def test_document():
    _run_workers("document")
    doc = side_state(PAYLOAD).read(HOOK_DEDUP)
    assert doc["total"] == WORKERS * M
    assert sorted(k for k in doc if k.startswith("p")) == sorted(f"p{i}" for i in range(WORKERS))


def test_tally():
    _run_workers("tally")
    verdicts = side_state(PAYLOAD).read(GATE_TALLY)["g0"]
    assert len(verdicts) == WORKERS * M
    assert set(verdicts) == {f"{i}:{m}" for i in range(WORKERS) for m in range(M)}


def test_append_log():
    _run_workers("append_log")
    path = side_state(PAYLOAD).path(HOOK_EVENTS)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(rows) == WORKERS * M
    assert {(r["w"], r["m"]) for r in rows} == {(i, m) for i in range(WORKERS) for m in range(M)}


def test_keyed_set():
    _run_workers("keyed_set")
    mapping = side_state(PAYLOAD).read(DISPATCH_REGISTRY)
    assert sorted(mapping) == sorted(f"w{i}" for i in range(WORKERS))
    assert all(v == str(M - 1) for v in mapping.values())


def test_flag(tmp_path):
    _run_workers("flag")
    assert side_state(PAYLOAD).read(SESSION_ACTIVITY) is True
    own = tmp_path / "observability" / "sessions" / "contend"
    # Exactly one entry: FLAG is not a locked kind, so no .lock sidecar exists.
    # A locked kind would leave "<name>.lock" beside its value file.
    assert [p.name for p in own.iterdir()] == ["session-activity"]


def test_open_gate_semantics_first_of_eight_wins_once():
    body = "r = st.update(GATE_TALLY, lambda v: [] if v is None else v, key='g6'); print(int(r.applied and r.previous is None))"
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _PRELUDE + body, _HOOK_SCRIPTS_DIR, str(i), "1"],
            env=dict(os.environ),
            stdout=subprocess.PIPE,
            text=True,
        )
        for i in range(WORKERS)
    ]
    firsts = [int(p.communicate(timeout=60)[0].strip()) for p in procs]
    assert sum(firsts) == 1
