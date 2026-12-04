"""Offline demo output must agree with the observed page-opening result."""

import os
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("watched_status, suppress_open, opener_status, attempts", [
    (17, False, 0, 0),
    (0, True, 0, 0),
    (0, False, 9, 1),
])
def test_offline_demo_does_not_claim_it_opened_a_page_when_it_did_not(
    tmp_path, watched_status, suppress_open, opener_status, attempts,
):
    commands = {
        "networksetup": "exit 0",
        "route": "exit 1",
        "ping": "exit 1",
        "curl": 'echo \'{"version":"fixture"}\'',
        "uv": f"exit {watched_status}",
        "open": f'echo opened >> "$OPEN_ATTEMPTS"; exit {opener_status}',
    }
    for name, command in commands.items():
        stub = tmp_path / name
        stub.write_text(f"#!/bin/sh\n{command}\n")
        stub.chmod(0o700)
    calls = tmp_path / "open-attempts"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "OPEN_ATTEMPTS": str(calls),
        "CONSCIENCE_NO_OPEN": "1" if suppress_open else "",
    }
    result = subprocess.run(
        ["bash", str(ROOT / "scripts/offline_demo.sh")],
        env=env, capture_output=True, text=True, timeout=20,
    )

    if watched_status:
        assert result.returncode == watched_status
    assert len(calls.read_text().splitlines() if calls.exists() else []) == attempts
    assert "Opened " not in result.stdout


@pytest.mark.parametrize("suppress_open, opener_status, said", [
    (False, 0, "Opened it in your browser."),
    (True, 0, "Not opening it (CONSCIENCE_NO_OPEN is set)."),
    (False, 9, "Could not open it (open exited 9)"),
])
def test_offline_demo_names_the_page_and_says_what_became_of_it(
    tmp_path, suppress_open, opener_status, said,
):
    commands = {
        "networksetup": "exit 0",
        "route": "exit 1",
        "ping": "exit 1",
        "curl": 'echo \'{"version":"fixture"}\'',
        "uv": "exit 0",
        "open": f'echo "$1" >> "$OPEN_ATTEMPTS"; exit {opener_status}',
    }
    for name, command in commands.items():
        stub = tmp_path / name
        stub.write_text(f"#!/bin/sh\n{command}\n")
        stub.chmod(0o700)
    calls = tmp_path / "open-attempts"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "OPEN_ATTEMPTS": str(calls),
        "CONSCIENCE_NO_OPEN": "1" if suppress_open else "",
    }
    result = subprocess.run(
        ["bash", str(ROOT / "scripts/offline_demo.sh")],
        env=env, capture_output=True, text=True, timeout=20,
    )
    page = str(Path.home() / "Library/Application Support/conscience-demo/visual/index.html")
    assert result.returncode == 0                 # the run passed; opening is not the run
    assert f"Written: {page}" in result.stdout and said in result.stdout
    opened = calls.read_text().splitlines() if calls.exists() else []
    assert opened == ([] if suppress_open else [page])
