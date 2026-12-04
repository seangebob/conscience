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
"""

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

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
            raise ModelUnavailable(
                f"no local model server at {host} ({error.__class__.__name__}).\n"
                f"          Set it up once — the only step that downloads: {SETUP}") from None
        found = {m.get("name"): str(m.get("digest", "")).removeprefix("sha256:")
                 for m in tags.get("models", [])}
        if MODEL not in found:
            raise ModelUnavailable(f"{MODEL} is not installed. Run once: ollama pull {MODEL}")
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
