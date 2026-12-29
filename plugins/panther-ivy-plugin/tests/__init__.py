# panther-ivy-plugin integration tests
#
# pytest imports this package before conftest.py and before every test file, so this is
# where a run under an older Python than the hooks' ends. SystemExit, because pytest
# prints any other exception from here with a traceback. Under --noconftest it
# comes here later and prints one for SystemExit too, which ends with the line. An older
# Python must be able to read this file.

import sys

if sys.version_info < (3, 11):
    sys.exit(
        "The plugin's tests need Python 3.11 or newer, because the hooks run under 3.11; "
        "this is Python {}.{}: see under \"The tests need Python 3.11\" in "
        "plugins/panther-ivy-plugin/README.md".format(*sys.version_info[:2])
    )
