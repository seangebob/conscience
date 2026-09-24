import os
import tempfile

# Before anything imports memgraph.db, which reads this once to decide where the
# owner's data lives: no test may ever reach the real data directory, even to
# read it. A test that did once passed on the owner's machine only because
# their real memory.db happened to have the tables it needed, and failed on CI
# where it did not. Subprocess tests inherit this too.
_ISOLATED = tempfile.mkdtemp(prefix="memgraph-tests-")
os.environ["MEMGRAPH_DATA_DIR"] = _ISOLATED

import pytest  # noqa: E402

from memgraph import netguard  # noqa: E402


@pytest.fixture(autouse=True)
def no_network():
    """Every test runs with outbound networking disabled."""
    netguard.install()
    yield
    netguard.uninstall()
