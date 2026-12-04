# Testing

```sh
uv run pytest -m quick    # 106 tests, about 7 seconds: every stage and every privacy guarantee
uv run pytest             # the full suite, about 2 minutes
```
The quick set needs neither model. Running fewer tests changes nothing about how conscience runs; the full set is what catches a regression.

Every test runs with outbound networking blocked, and none reads your real data folder: `tests/conftest.py` points the suite at an empty temporary one before anything loads. `tests/test_demo.py` runs the whole pipeline on the demo history, where every relationship is written to have a known shape and both of the real chat.db's encoding quirks are present. Nothing runs the tests automatically; run them yourself before trusting a change.
