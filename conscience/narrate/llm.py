"""M6.2: the local model — exactly which one, reached without leaving the machine.

Ollama serves it on this Mac, on 127.0.0.1: the network guard has kept
loopback open for this since M0, and the client refuses any other host and
ignores proxy settings, so a configured proxy cannot route a prompt off the
machine.

The model is pinned like M5's: a name, and the digest of its manifest — the
ID `ollama list` shows. A model answering to the name with another digest is
refused, because a later `ollama pull` would otherwise change every narration
with nothing to say so, and M7's numbers would describe a model no longer
there.

Installing Ollama and pulling the model are the owner's setup steps, like
`scripts/fetch_model.py`. Nothing here downloads.

Answering on 127.0.0.1 is not enough: the Ollama app's server answers there
too, and reaches ollama.com. So before anything is asked, the process
listening on the port is looked up, and only a plain `ollama serve` of this
user, started with OLLAMA_NO_CLOUD=1, is used (`confirm_private`). It is looked
up again before every request, since a run lasts long enough for another
server to take the port.
"""

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from conscience import failures

HOST = "http://127.0.0.1:11434"
# Re-pinned 2026-11-28 from qwen2.5:7b to the build the owner installed. No
# narration had been written by the old pin, so no number changes meaning.
MODEL = "qwen3.5:9b"
DIGEST = "d63f830f28d515fefea546f213fca7a75e9dd5176ef51a6deabc952d1c99a911"
MODEL_ID = f"{MODEL}@{DIGEST[:12]}"
OPTIONS = {
    "temperature": 0.2,     # low: the same question should get the same answer
    "num_ctx": 8192,        # Ollama's default is smaller, and it cuts a long prompt silently
    "num_predict": 512,     # short outputs: small models drift over long ones
}
# Qwen3.5 reasons out loud before answering unless told not to. Left on, it
# spent its whole 512-token budget thinking and returned an empty answer (tried
# on made-up messages, 2026-11-28); off, it wrote four cited sentences in 2 s.
# Thinking also is not what M7 measures: only the answer is parsed and kept.
THINK = False
# Not `brew services` or the Ollama app: with Ollama's defaults its server reaches
# ollama.com (its cloud features) and the app checks for updates every hour, which
# scripts/netlog.py caught. OLLAMA_NO_CLOUD=1 on a plain `ollama serve`: nothing.
SETUP = (f"brew install ollama, then keep `OLLAMA_NO_CLOUD=1 ollama serve` running in a terminal"
         f" and run `ollama pull {MODEL}` once")


class ModelUnavailable(RuntimeError):
    pass


class NotPrivate(ModelUnavailable):
    """A server answers, but nothing confirms it keeps to this machine: a
    privacy failure, never a reason to carry on without it quietly."""

    def __init__(self, reason: str, fix: str):
        super().__init__(f"refusing the local model server: {reason}; nothing of yours"
                         f" was sent to it. {fix}")
        self.reason, self.fix = reason, fix


# Absolute paths: a PATH that put another `ps` first could answer for it.
LSOF, PS = "/usr/sbin/lsof", "/bin/ps"
# The app starts its own server as a child of itself. Its `ollama` is also the
# one on PATH (/usr/local/bin/ollama links into the app), so the program alone
# can't tell the app's server from one the owner started: the parent can.
APP = "/Ollama.app/Contents/MacOS/"
# Ollama reads the variable as a Go bool; only the plain spellings of true count here.
NO_CLOUD = re.compile(r"(?:^|\s)OLLAMA_NO_CLOUD=(\S*)")
RUN_PRIVATELY = "keep `OLLAMA_NO_CLOUD=1 ollama serve` running in a terminal instead"
QUIT_APP = ("Quit the Ollama app (menu bar › Quit Ollama; if it will not quit:"
            f" `pkill -x Ollama`), and {RUN_PRIVATELY}")


@dataclass(frozen=True)
class Listener:
    """A process listening on the model's port, as lsof and ps report it."""
    pid: int
    uid: int
    executable: str
    command: str
    parent: str         # the parent's executable: the app, for the app's own server
    environment: str    # what `ps -E` adds after the command: empty when it can't be read


def _run(*argv: str) -> str:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout


def listeners(port: int) -> list[Listener]:
    """Every process listening on `port`, read from lsof (no DNS, no port names)."""
    found, pid = {}, None
    for line in _run(LSOF, "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpu").splitlines():
        if line[:1] == "p" and line[1:].isdigit():
            pid = int(line[1:])
            found.setdefault(pid, -1)
        elif line[:1] == "u" and line[1:].isdigit() and pid is not None:
            found[pid] = int(line[1:])
    out = []
    for pid, uid in found.items():
        executable = _run(PS, "-ww", "-o", "comm=", "-p", str(pid)).strip()
        command = _run(PS, "-ww", "-o", "command=", "-p", str(pid)).rstrip("\n")
        full = _run(PS, "-ww", "-E", "-o", "command=", "-p", str(pid)).rstrip("\n")
        environment = full[len(command):] if command and full.startswith(command) else ""
        ppid = _run(PS, "-o", "ppid=", "-p", str(pid)).strip()
        parent = _run(PS, "-ww", "-o", "comm=", "-p", ppid).strip() if ppid.isdigit() else ""
        out.append(Listener(pid, uid, executable, command, parent, environment))
    return out


def private_problem(found: list[Listener], uid: int) -> tuple[str, str] | None:
    """None when every process on the port is this user's own `ollama serve`
    started with OLLAMA_NO_CLOUD=1; otherwise why not, and what to do.

    The environment comes from `ps -E` as one line, so a value with a space in
    it could imitate the variable. That is the owner's own process: this guards
    against a server started the wrong way, not against one built to deceive."""
    if not found:
        return ("no process of yours is listening on the model's port, so nothing confirms it"
                " is private",
                "Your server may have stopped, or the port may be another user's or forwarded"
                f" from elsewhere: free the port, and {RUN_PRIVATELY}")
    for p in found:
        stop = f"Stop it (Ctrl-C in its terminal, or `kill {p.pid}`), and {RUN_PRIVATELY}"
        if APP in p.parent:
            return (f"the server on the model's port is the Ollama app's (pid {p.pid}),"
                    " which reaches ollama.com and checks for updates", QUIT_APP)
        if p.uid != uid:
            return (f"the server on the model's port (pid {p.pid}) belongs to another user,"
                    " so its settings can't be read",
                    f"Ask them to stop it, and {RUN_PRIVATELY}")
        name = os.path.basename(p.executable) or "unknown"
        if name != "ollama":
            return (f"something other than Ollama is using the model's port: pid {p.pid},"
                    f" `{name}`, which is not `ollama serve`", stop)
        if "serve" not in p.command.split()[1:2]:
            return (f"the process on the model's port (pid {p.pid}, `{name}`) is not"
                    " `ollama serve`", stop)
        match = NO_CLOUD.search(p.environment)
        if not match:
            return (f"the Ollama server (pid {p.pid}) was started without OLLAMA_NO_CLOUD=1,"
                    " so its cloud features are on", stop)
        if match.group(1).lower() not in ("1", "true"):
            return (f"the Ollama server (pid {p.pid}) was started with"
                    f" OLLAMA_NO_CLOUD={match.group(1)}, not 1, so its cloud features may be on",
                    stop)
    return None


def confirm_private(host: str) -> None:
    """Raise NotPrivate unless the server at `host` is confirmed private."""
    port = urllib.parse.urlsplit(host).port
    problem = private_problem(listeners(port), os.getuid()) if port else (
        f"no port in {host}, so the process serving it can't be looked up",
        f"Use the default, {HOST}")
    if problem:
        raise NotPrivate(*problem)


@dataclass(frozen=True)
class Reply:
    text: str
    done_reason: str        # "stop", or "length" when it ran out of room
    prompt_tokens: int
    output_tokens: int
    seconds: float


def _call(host: str, path: str, body: dict | None = None, timeout: float = 600) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(host + path, data=data,
                                     headers={"Content-Type": "application/json"})
    # No proxies, decided per request: a loopback request must never be handed
    # to one, whatever the environment says by the time it is made.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=timeout) as response:
        return json.load(response)


class Ollama:
    """The pinned model, checked before it is asked anything."""

    model_id = MODEL_ID

    def __init__(self, host: str | None = None):
        host = host or HOST
        if not host.startswith(("http://127.0.0.1:", "http://localhost:", "http://[::1]:")):
            raise ModelUnavailable(f"refusing a model server that is not on this machine: {host}")
        self.host = host
        try:
            tags = _call(host, "/api/tags", timeout=5)
        except (urllib.error.URLError, OSError) as error:
            raise ModelUnavailable(str(failures.model_not_running(host, SETUP))) from None
        # Looked up after it answers, so "nothing there" keeps its own message, and
        # before what it has installed is judged: a server that isn't private is
        # the first thing to say. Listing its models sent nothing of the owner's.
        confirm_private(host)
        found = {m.get("name"): str(m.get("digest", "")).removeprefix("sha256:")
                 for m in tags.get("models", [])}
        if MODEL not in found:
            raise ModelUnavailable(str(failures.model_not_pulled(MODEL)))
        if found[MODEL] != DIGEST:
            raise ModelUnavailable(
                f"{MODEL} here is build {found[MODEL][:12]}, not the pinned {DIGEST[:12]}."
                " Every narration and M7's numbers are tied to the pinned build: pull that"
                " one, or change the pin in conscience/narrate/llm.py on purpose.")

    def generate(self, system: str, user: str, *, seed: int, think: bool = THINK,
                 num_predict: int | None = None) -> Reply:
        """`think` and `num_predict` are for M7's judge trials only; narration
        always asks with the pinned settings. Thinking spends tokens before the
        answer, so a trial that turns it on gives it room."""
        # Again for every request: a run takes minutes, and if the server stops in
        # that time the app's can take its port. A few hundredths of a second.
        confirm_private(self.host)
        started = time.perf_counter()
        options = {**OPTIONS, "seed": seed}
        if num_predict:
            options["num_predict"] = num_predict
        reply = _call(self.host, "/api/chat", {
            "model": MODEL,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "stream": False,
            "think": think,
            "options": options,
        })
        return Reply(reply.get("message", {}).get("content", ""), reply.get("done_reason", ""),
                     int(reply.get("prompt_eval_count", 0)), int(reply.get("eval_count", 0)),
                     time.perf_counter() - started)
