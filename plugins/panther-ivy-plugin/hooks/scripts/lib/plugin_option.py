#!/usr/bin/env python3
"""Plugin options as a hook reads them: booleans and their twins under one rule, numbers, strings.

Leaf module: stdlib only. ``hook_utils`` re-exports it and its own modules
(``io``, ``unfinished``) import it, so it must not import ``hook_utils``.

A plugin option the user sets in Claude Code's plugin configuration reaches a
hook as ``CLAUDE_PLUGIN_OPTION_<KEY>`` (the key upper-cased). Each boolean one
also has an older environment variable that developers and tests set. One rule
covers both (Statusline Repair ticket 16, ADR 0005): **a value that moves the
behaviour away from its default wins, from either name.** A default-off key is
on if either name says on; a default-on key is off if either says off.

Both names parse through one spelling set -- on ``1``/``true``/``yes``/``on``,
off ``0``/``false``/``no``/``off``, matched after ``strip().lower()``. Empty or
any other text is no opinion. The launcher's ``plugin_flag`` shell function
(``scripts/workspace-common.sh``) and the engine's ``_Key`` ``bool`` kind
implement the same set; ``tests/test_plugin_options.py`` pins the three equal,
since ADR 0002 allows no shared import.

A numeric option reaches a hook as the text of the stored number, and a
hand-edited settings file or an environment variable can deliver any text.
``parse_number`` turns that text into a finite number or into no opinion, and
stops there: the range a number must fall in and the order between two names
differ per option, so they belong to the hook that owns the option.

A string option that has an environment variable beside it has no either-wins
rule: neither value is "off the default". ``plugin_string`` reads the variable
first, so a value set for one launch decides before the stored option, and a
blank value from either name is no value. The launcher's ``plugin_string``
shell function (``scripts/workspace-common.sh``) is the same rule;
``tests/test_plugin_options.py`` holds the two equal over one table.
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping

ON = frozenset({"1", "true", "yes", "on"})
OFF = frozenset({"0", "false", "no", "off"})

#: The characters ``plugin_string`` strips from each end of a value. Spelt out,
#: and not ``str.strip()``'s own set, because the shell reader must strip
#: exactly the same ones: a shell's space class follows the locale and takes a
#: no-break space under UTF-8 but not under C.
OUTER_WHITESPACE = " \t\n\r\f\v"

_OPTION_PREFIX = "CLAUDE_PLUGIN_OPTION_"


def parse_bool(raw: str | None) -> bool | None:
    """Parse one value under the spelling set.

    Args:
        raw: The variable's value, or ``None`` when it is unset.

    Returns:
        ``True`` or ``False`` for a recognised spelling; ``None`` for an unset,
        empty or unrecognised value, which is no opinion.
    """
    if raw is None:
        return None
    text = raw.strip().lower()
    if text in ON:
        return True
    if text in OFF:
        return False
    return None


def parse_number(raw: str | None) -> float | None:
    """Parse one value as a finite number.

    It applies no range and reads no environment: zero and a negative are
    numbers here, and the caller decides what they mean.

    Args:
        raw: The variable's value, or ``None`` when it is unset.

    Returns:
        The number, for text ``float`` accepts and that is finite; ``None``
        for an unset, empty or non-numeric value, a NaN or an infinity, which
        is no opinion.
    """
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def option_env(key: str) -> str:
    """Return the environment name Claude Code exports a plugin option under.

    Args:
        key: The option's key as ``plugin.json`` ``userConfig`` names it.

    Returns:
        ``CLAUDE_PLUGIN_OPTION_`` followed by the key upper-cased.
    """
    return _OPTION_PREFIX + key.upper()


def flag_movers(
    key: str,
    env: str,
    default: bool,
    environ: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """The environment names whose value moves a boolean option off its default.

    A hook line that tells the user a default was overridden names these: the
    source that made a choice is the one to change to undo it.

    Args:
        key: The option's ``userConfig`` key, e.g. ``"injection_mirror"``.
        env: The older environment variable that also sets it.
        default: The behaviour when neither name moves it.
        environ: The environment to read; the process environment if omitted.

    Returns:
        The names that parse to ``not default``, the option's own name first.
        Empty when the default stands.
    """
    source = os.environ if environ is None else environ
    return tuple(
        name for name in (option_env(key), env) if parse_bool(source.get(name)) is (not default)
    )


def plugin_flag(
    key: str,
    env: str,
    default: bool,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Whether a boolean plugin option is on, reading both of its names.

    Args:
        key: The option's ``userConfig`` key, e.g. ``"injection_mirror"``.
        env: The older environment variable that also sets it.
        default: The behaviour when neither name moves it.
        environ: The environment to read; the process environment if omitted.

    Returns:
        ``not default`` when either name parses to ``not default``, else
        ``default``.
    """
    # Defined by `flag_movers` so that "is it moved" and "what moved it" are
    # one rule and cannot disagree.
    return (not default) if flag_movers(key, env, default, environ) else default


def plugin_string(
    key: str,
    env: str,
    environ: Mapping[str, str] | None = None,
) -> tuple[str, str]:
    """A string plugin option and the name that supplied it; the variable decides first.

    Each value is stripped of ``OUTER_WHITESPACE`` at both ends, and one that is
    then empty is no value. Case and inner whitespace are kept. What the value
    means, and whether it names anything that exists, is the caller's.

    Args:
        key: The option's ``userConfig`` key, e.g. ``"starting_workspace"``.
        env: The environment variable that sets it for one launch.
        environ: The environment to read; the process environment if omitted.

    Returns:
        The value and its source: ``env`` when the variable holds a value, else
        ``"the plugin option <key>"`` when the stored option does. ``("", "")``
        when neither does.
    """
    source = os.environ if environ is None else environ
    for name, label in ((env, env), (option_env(key), f"the plugin option {key}")):
        value = source.get(name, "").strip(OUTER_WHITESPACE)
        if value:
            return value, label
    return "", ""
