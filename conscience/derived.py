"""Everything derived from M1's messages and M2's people, in teardown order.

Each layer above M2 holds foreign keys into `persons` and message ids in its
evidence, so none of them can outlive a rebuild of either. M1 and M2 drop this
list before their own tables.

It lives here, in one place, because keeping the names anywhere else has gone
wrong four times: once per table added, each time breaking `resolve` and
`ingest` with a foreign key error that named nothing you could act on. A test
reads the CREATE statements out of every layer's schema and asserts each table
appears below, so a fifth one fails a test rather than the pipeline.
"""

from conscience.graph import ALL_OBJECTS as _GRAPH
from conscience.ground import GROUND_OBJECTS as _GROUND
from conscience.narrate import NARRATE_OBJECTS as _NARRATE
from conscience.retrieve import RETRIEVE_OBJECTS as _RETRIEVE
from conscience.signal import SIGNAL_OBJECTS as _SIGNAL

# Newest layer first: M7 checks M6's sentences, M6 narrates M5's picks, M5 selects from M4's
# relationships, M4 is built on M3's people-level attribution, and all of them
# sit on M2.
DERIVED_OBJECTS = _GROUND + _NARRATE + _RETRIEVE + _SIGNAL + _GRAPH
