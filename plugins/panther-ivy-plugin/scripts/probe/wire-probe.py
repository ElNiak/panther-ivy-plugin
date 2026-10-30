#!/usr/bin/env python3
"""One-command wire probe: did a hook's ``additionalContext`` reach a model?

Runs one headless ``claude -p`` case with the plugin loaded from ``--plugin-dir``,
then scores it from the three channels that were measured to be distinct on
Claude Code 2.1.267 (``.scratch/hook-tool-contract/research/01-delivery-by-event.md``):

* **load** -- the stream's ``init`` event must list the plugin; otherwise the run
  is void and the script exits 2. It never skips.
* **emission** -- ``--debug-file`` lines (``-p`` writes no per-session debug file
  under ``~/.claude/debug``) and ``hook_success`` transcript attachments.
* **delivery** -- a ``hook_additional_context`` attachment carrying the
  discriminator in the parent transcript, or in a subagent transcript.

Usage::

    wire-probe.py run --case laws
    wire-probe.py run --prompt "..." --token "grep-unique text" --expect-delivery parent
    wire-probe.py score --run ~/.claude/panther-ivy-plugin/probes/<run-dir>
    wire-probe.py list-cases

Run the ``run`` subcommand with the Bash sandbox OFF: ``claude -p`` needs
``~/.claude/projects`` and the plugin's servers need the network. ``score`` and
``--dry-run`` work inside the sandbox.

Exit codes: 0 PASS, 1 FAIL (the plugin loaded and the run did not do what its
case expects: an expectation unmet, or a recording error), 2 VOID (the run says
nothing about the plugin: it did not load, a rate limit was hit, the session was
not ready, the operator interrupted the recording, or the recording did not
finish; a case refused before launch exits 2 too), 3 INCONCLUSIVE (the turn cap
or the clock ended it -- never a verdict).

A recording error -- the wire probe's own work failing after the session started,
such as a ``KILL:`` line that finds no server -- prints its traceback on stderr,
and the completed record is then scored like any other: the judge, not the error,
decides the exit code. An operator's Ctrl-C ends the script at once; its record
is complete, and scoring it gives the VOID.

This file is the command line only: a case is recorded by ``wire_probe.record`` and judged by
``wire_probe.judge``, the package beside it.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
CASES_DIR = Path(__file__).resolve().parent / "cases"
DEFAULT_OUT_ROOT = Path.home() / ".claude" / "panther-ivy-plugin" / "probes"
PROJECTS_DIR = Path.home() / ".claude" / "projects"

# The library is a package beside this script. Every caller runs the script by its path, so the
# script puts its own directory on ``sys.path`` before importing it.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from wire_probe import EXIT_PASS, EXIT_VOID, CaseRefused, RecordingError, Roots, judge, record  # noqa: E402


def score_run(out: Path) -> int:
    """Judge a saved run directory, print what the judge found, and return the exit code.

    Args:
        out: A run directory written by ``wire_probe.record``.

    Returns:
        One of the judge's exit codes.
    """
    verdict = judge(out, projects=PROJECTS_DIR)
    for line in verdict.lines:
        print(line)
    return verdict.exit_code


def _overrides(args: argparse.Namespace) -> dict:
    """The command line's settings a case is loaded with: a key only for a flag that was given."""
    overrides: dict = {}
    if args.prompt:
        overrides["prompt"] = args.prompt
    if args.prompt_file:
        overrides["prompt"] = Path(args.prompt_file).read_text()
    if args.messages:
        overrides["messages"] = [
            ln.rstrip("\n") for ln in Path(args.messages).read_text().splitlines() if ln.strip()
        ]
    if args.token:
        overrides["tokens"] = list(args.token)
    expect = {"event": args.expect_event, "hook": args.expect_hook, "delivery": args.expect_delivery}
    overrides["expect"] = {key: value for key, value in expect.items() if value}
    if args.allowed_tools:
        overrides["allowed_tools"] = args.allowed_tools
    overrides["max_turns"] = args.max_turns
    overrides["env"] = dict(item.partition("=")[::2] for item in args.env or [])
    return overrides


def main(argv: list[str] | None = None) -> int:
    """CLI entry point.

    Args:
        argv: Argument vector without the program name; defaults to ``sys.argv``.

    Returns:
        The process exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="execute one headless case, then score it")
    run.add_argument("--case", help=f"case name under {CASES_DIR}")
    run.add_argument("--prompt")
    run.add_argument("--prompt-file")
    run.add_argument("--messages", help="file with one user message per line (multi-turn)")
    run.add_argument("--token", action="append", help="grep-unique discriminator (repeatable)")
    run.add_argument("--expect-event")
    run.add_argument("--expect-hook", help="substring of the hook script path, e.g. workspace/scope.py")
    run.add_argument("--expect-delivery", choices=["parent", "subagent", "none", "any"])
    run.add_argument("--allowed-tools")
    run.add_argument("--max-turns", type=int)
    run.add_argument("--plugin-dir")
    run.add_argument("--cwd")
    run.add_argument("--env", action="append", help="KEY=VALUE for the claude process")
    run.add_argument("--name")
    run.add_argument("--out-dir")
    run.add_argument("--timeout", type=int, default=900)
    run.add_argument("--dry-run", action="store_true")
    score = sub.add_parser("score", help="re-score a saved run directory")
    score.add_argument("--run", required=True)
    sub.add_parser("list-cases", help="list case files")
    args = parser.parse_args(argv)

    if args.command == "list-cases":
        for path in sorted(CASES_DIR.glob("*.json")):
            try:
                desc = json.loads(path.read_text()).get("description", "")
            except json.JSONDecodeError:
                desc = "(invalid JSON)"
            print(f"{path.stem:<24} {desc}")
        return EXIT_PASS
    if args.command == "score":
        return score_run(Path(args.run).resolve())

    roots = Roots(plugin=Path(args.plugin_dir or PLUGIN_ROOT), cwd=Path(args.cwd or os.getcwd()))
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    name = args.name or args.case or "adhoc"
    out = Path(args.out_dir).resolve() if args.out_dir else DEFAULT_OUT_ROOT / f"{name}-{stamp}"
    # A refused case is refused inside ``record``, before the run directory or the scratch tree
    # exists.
    case = CASES_DIR / f"{args.case}.json" if args.case else {}
    try:
        record(case, out, overrides=_overrides(args), roots=roots, timeout=args.timeout, dry_run=args.dry_run)
    except RecordingError as error:
        # The record is complete and names the error. Only the judge can tell its FAIL from a VOID
        # cause that wins over it, so the traceback goes to stderr and the record is scored.
        print(error.error.get("traceback") or str(error), file=sys.stderr, end="", flush=True)
    if args.dry_run:
        return EXIT_PASS
    return score_run(out)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CaseRefused as refused:
        # A case refused before anything is launched says nothing about the plugin,
        # so it exits VOID, with its reason on stderr.
        print(refused, file=sys.stderr)
        sys.exit(EXIT_VOID)
