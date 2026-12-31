"""Drop loaded modules from ``sys.modules``, a package with all its submodules.

A test that needs fresh module-level state drops the module, and the next import
builds it again. A package removed alone leaves its submodules loaded, and a
submodule whose parent package is gone cannot be reloaded. So a test drops
modules through this helper, not by hand. ``tests/test_shared_helper_discipline.py``
refuses the other way and lists its one exception.

Whoever imported something from a dropped module keeps the old object: a test
file that did so at its top, or a loaded module outside the dropped names. A
later import then builds a second copy beside it, and a class or an enum member of
one is not the other's. Drop no more than the test needs, or put back what was
dropped.
"""

from __future__ import annotations

import sys
from types import ModuleType


def drop_modules(*names: str) -> dict[str, ModuleType]:
    """Remove modules from ``sys.modules``, each with every submodule of it.

    Args:
        *names: Dotted names. One that is not loaded is skipped.

    Returns:
        The removed entries by name. A test that must leave no second copy behind
        drops the names again when it is done and passes this to
        ``sys.modules.update``. Neither step touches the attribute that the
        parent package of a dropped module holds for it.
    """
    prefixes = tuple(f"{name}." for name in names)
    dropped = [
        key for key in list(sys.modules) if key in names or key.startswith(prefixes)
    ]
    return {key: sys.modules.pop(key) for key in dropped}
