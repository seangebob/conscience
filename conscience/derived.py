# Every table built on M1's messages and M2's people, in teardown order. A new table must be added
# here; a test checks.

from conscience.graph import ALL_OBJECTS as _GRAPH
from conscience.ground import GROUND_OBJECTS as _GROUND
from conscience.narrate import NARRATE_OBJECTS as _NARRATE
from conscience.retrieve import RETRIEVE_OBJECTS as _RETRIEVE
from conscience.signal import SIGNAL_OBJECTS as _SIGNAL

# Newest layer first.
DERIVED_OBJECTS = _GROUND + _NARRATE + _RETRIEVE + _SIGNAL + _GRAPH
