#!/bin/bash
# M9: the wifi-off run, ready to screen-record.
#
#   1. Quit the Ollama app if it is running: the script starts its own model
#      server, with Ollama's cloud features off (OLLAMA_NO_CLOUD=1).
#   2. Turn wifi off (and unplug ethernet).
#   3. Start a screen recording that shows the menu bar.
#   4. ./scripts/offline_demo.sh
#
# Why not the app: with its defaults, Ollama's server reaches ollama.com
# (its cloud features), and the app checks for updates every hour. netlog
# caught both (2026-12-01); with OLLAMA_NO_CLOUD=1 and no app, nothing.
#
# It shows the Mac is offline, and stops if it is not, so a recording of it
# cannot be a recording of an online run. Then it runs every step on the
# made-up demo history, local model included, under scripts/netlog.py (the
# operating system's own log of every connection), and opens the page. The
# pinned model is required, not just a server that answers: without it the
# run fails rather than skipping narrate and ground, and a failed run opens
# no page.
# Everything on screen is about people who do not exist.
#
#   --anyway   run while online (for trying it out; the recording must not use this)
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

ANYWAY=0
[[ "${1:-}" == "--anyway" ]] && ANYWAY=1
DEMO="$HOME/Library/Application Support/conscience-demo"
step() { printf '\n\033[1m== %s\033[0m\n' "$1"; }

step "Is this Mac offline?"
date
wifi=$(networksetup -listallhardwareports | awk '/Wi-Fi|AirPort/{getline; print $2; exit}')
[[ -n "$wifi" ]] && networksetup -getairportpower "$wifi"
if route -n get default >/dev/null 2>&1; then
  echo "A default route exists: this Mac can reach a network."
  online=1
else
  echo "No default route: nothing outside this Mac can be reached."
  online=0
fi
if ping -c 1 -t 2 1.1.1.1 >/dev/null 2>&1; then
  echo "ping 1.1.1.1: answered"
  online=1
else
  echo "ping 1.1.1.1: no answer"
fi
if [[ $online -eq 1 && $ANYWAY -eq 0 ]]; then
  echo
  echo "This Mac is online. Turn wifi off (and unplug ethernet), then run this again."
  exit 1
fi

step "The local model, on 127.0.0.1 only, with Ollama's cloud features off"
SERVER=""
if curl -s -m 3 http://127.0.0.1:11434/api/version >/dev/null; then
  echo "A model server is already running. If it is the Ollama app, it also checks for"
  echo "updates and reaches ollama.com when online; quit it to let this script start its own."
else
  OLLAMA=$(command -v ollama || echo /Applications/Ollama.app/Contents/Resources/ollama)
  if [[ ! -x "$OLLAMA" ]]; then
    echo "Ollama is not installed: see docs/setup.md, step 9."
    exit 1
  fi
  OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 "$OLLAMA" serve >/dev/null 2>&1 &
  SERVER=$!
  trap '[[ -n "$SERVER" ]] && kill "$SERVER" 2>/dev/null' EXIT
  for _ in $(seq 1 30); do curl -s -m 1 http://127.0.0.1:11434/api/version >/dev/null && break; sleep 1; done
  echo "Started: OLLAMA_NO_CLOUD=1 $OLLAMA serve (stopped again at the end)"
fi
curl -s -m 3 http://127.0.0.1:11434/api/version || { echo "The model server did not start."; exit 1; }
echo

step "Every step, on the made-up history, watched by the operating system"
# --offline: otherwise uv re-checks the spaCy model's download with GitHub first.
export UV_OFFLINE=1
uv run --offline python scripts/netlog.py -- \
  .venv/bin/python scripts/demo.py --require-model --dir "$DEMO"
result=$?
if [[ $result -ne 0 ]]; then
  echo
  echo "The run failed (exit $result): this is not a recording of a complete offline run."
  exit $result
fi

step "The page"
page="$DEMO/visual/index.html"
echo "Written: $page"
if [[ -n "${CONSCIENCE_NO_OPEN:-}" ]]; then
  echo "Not opening it (CONSCIENCE_NO_OPEN is set)."
else
  open "$page"
  opener=$?
  if [[ $opener -eq 0 ]]; then
    echo "Opened it in your browser."
  else
    echo "Could not open it (open exited $opener): open the file above yourself."
  fi
fi
echo "Drag the timeline: Theo fades after he moves away; Sam goes quiet for a year and comes back."
echo "Click Maya, then a citation, to open the message behind a sentence."
exit $result
