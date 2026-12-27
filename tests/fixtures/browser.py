# Drives headless Chrome over its debugging pipe, with no package: its own empty profile, real time,
# and no name it could look up, so nothing gets out whatever a page tries.

import base64
import json
import os
import select
import shutil
import subprocess
import time
from pathlib import Path

APP = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
CHROME = str(APP) if APP.exists() else shutil.which("google-chrome") or shutil.which("chromium")
WAIT = 30      # seconds for any one answer


class Browser:
    def __init__(self, profile: Path) -> None:
        theirs_in, self.to = os.pipe()
        self.back, theirs_out = os.pipe()

        def wire():                       # Chrome reads commands on 3 and answers on 4
            a, b = os.dup(theirs_in), os.dup(theirs_out)
            os.dup2(a, 3)
            os.dup2(b, 4)

        self.process = subprocess.Popen(
            [CHROME, "--headless=new", "--remote-debugging-pipe", f"--user-data-dir={profile}",
             "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
             "--disable-component-update", "--disable-sync", "--disable-extensions",
             "--use-mock-keychain", "--password-store=basic", "--host-resolver-rules=MAP * ~NOTFOUND"],
            preexec_fn=wire, close_fds=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={"PATH": os.environ["PATH"], "HOME": str(profile)})
        os.close(theirs_in)
        os.close(theirs_out)
        self.sent, self.unread, self.events = 0, b"", []

    def close(self) -> None:
        self.process.terminate()
        self.process.wait(timeout=WAIT)
        os.close(self.to)
        os.close(self.back)

    def _read(self, until: float) -> dict:
        while b"\0" not in self.unread:
            if not select.select([self.back], [], [], max(0, until - time.monotonic()))[0]:
                raise TimeoutError("Chrome did not answer")
            more = os.read(self.back, 1 << 20)
            if not more:
                raise EOFError("Chrome stopped")
            self.unread += more
        message, _, self.unread = self.unread.partition(b"\0")
        return json.loads(message)

    def call(self, method: str, session: str | None = None, **params) -> dict:
        self.sent += 1
        number = self.sent
        message = {"id": number, "method": method, "params": params}
        if session:
            message["sessionId"] = session
        body = json.dumps(message).encode() + b"\0"
        while body:
            body = body[os.write(self.to, body):]
        until = time.monotonic() + WAIT
        while True:
            answer = self._read(until)
            if answer.get("id") == number:
                if "error" in answer:
                    raise RuntimeError(f"{method}: {answer['error']['message']}")
                return answer["result"]
            self.events.append(answer)

    def open(self, address: str, *, size=(1280, 800), still=False) -> "Tab":
        return Tab(self, address, size, still)


class Tab:
    def __init__(self, browser: Browser, address: str, size, still: bool) -> None:
        self.browser = browser
        self.target = browser.call("Target.createTarget", url="about:blank")["targetId"]
        self.session = browser.call("Target.attachToTarget", targetId=self.target, flatten=True)["sessionId"]
        for domain in ("Page", "Runtime", "Network", "Log"):
            self.call(f"{domain}.enable")
        self.call("Emulation.setDeviceMetricsOverride", width=size[0], height=size[1],
                  deviceScaleFactor=1, mobile=False)
        self.call("Emulation.setEmulatedMedia", features=[
            {"name": "prefers-reduced-motion", "value": "reduce" if still else "no-preference"}])
        self.call("Page.navigate", url=address)
        self.run("if (document.readyState !== 'complete')"
                 " await new Promise(done => addEventListener('load', done, { once: true }));")

    def call(self, method: str, **params) -> dict:
        return self.browser.call(method, self.session, **params)

    def run(self, code: str):
        # What `code` returns, run in the page as it stands.
        found = self.call("Runtime.evaluate", expression=f"(async () => {{ {code} }})()",
                          awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in found:
            details = found["exceptionDetails"]
            raise AssertionError(details.get("exception", {}).get("description", details["text"]))
        return found["result"].get("value")

    def picture(self, path: Path) -> None:
        path.write_bytes(base64.b64decode(self.call("Page.captureScreenshot")["data"]))

    def _events(self, method: str) -> list[dict]:
        return [e["params"] for e in self.browser.events
                if e.get("sessionId") == self.session and e["method"] == method]

    def errors(self) -> list[str]:
        # Anything thrown, refused by the page's policy, or not found.
        return ([e["exceptionDetails"]["text"] for e in self._events("Runtime.exceptionThrown")]
                + [e["entry"]["text"] for e in self._events("Log.entryAdded") if e["entry"]["level"] == "error"])

    def asked_for(self) -> list[str]:
        # Every address it asked for that isn't a file beside it.
        return sorted({e["request"]["url"] for e in self._events("Network.requestWillBeSent")
                       if not e["request"]["url"].startswith(("file:", "data:", "blob:"))})

    def close(self) -> None:
        self.browser.call("Target.closeTarget", targetId=self.target)
