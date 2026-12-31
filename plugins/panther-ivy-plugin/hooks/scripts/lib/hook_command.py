"""Which hook a command of ``hooks.json`` runs, read in one place.

A command holds two paths under the plugin root: ``scripts/start-python.sh``, which
starts Python, and then the hook script. The arguments that follow the script are the
hook's own.
"""

from __future__ import annotations

import shlex

PLUGIN_ROOT_TOKEN = "${CLAUDE_PLUGIN_ROOT}/"
_START_PYTHON = "scripts/start-python.sh"


def registered_script(command: str) -> tuple[str, list[str]] | None:
    """Find the hook script and its arguments in a command of ``hooks.json``.

    The command is read as argv, as the shell that runs it reads it, so a quoted path
    may hold a space. A command that ``shlex`` cannot split, because a quote is never
    closed, is split at its whitespace.

    Args:
        command: The command as ``hooks.json`` spells it.

    Returns:
        The script's path relative to the plugin root and the arguments after it, or
        None when the command names no script under the plugin root.
    """
    try:
        argv = shlex.split(command)
    except ValueError:
        argv = command.split()
    for position, argument in enumerate(argv):
        path = argument.removeprefix(PLUGIN_ROOT_TOKEN)
        if path != argument and path != _START_PYTHON:
            return path, argv[position + 1 :]
    return None
