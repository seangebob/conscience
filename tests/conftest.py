import pytest

from memgraph import netguard


@pytest.fixture(autouse=True)
def no_network():
    """Every test runs with outbound networking disabled."""
    netguard.install()
    yield
    netguard.uninstall()
