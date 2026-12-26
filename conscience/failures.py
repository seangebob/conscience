"""What can go wrong for someone running conscience, each said once, plainly.

Every failure here has one message, saying what happened, and one fix, the
thing to do next. `start` and the step that meets it print it from here, and
`doctor` takes what it shares from here, though it words some as a check.
docs/troubleshooting.md is the same list for people, and a test keeps the two
in step.

Messages name the app, the data folder, a count or a process: never a person
or a message.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Failure:
    key: str
    message: str        # what happened
    fix: str            # the one thing to do

    def __str__(self) -> str:
        return f"{self.message}\n  {self.fix}"


RUN_AGAIN = "then run `uv run python -m conscience start` again"


# --- access --------------------------------------------------------------------------

def no_access(app: str) -> Failure:
    return Failure(
        "no-access",
        "conscience needs Full Disk Access to read Messages and Contacts, and macOS has no way"
        " for an app to ask for it. System Settings is open at Privacy & Security › Full Disk"
        " Access.",
        f'Switch on "{app}", choose Quit & Reopen when macOS asks (or quit {app} with ⌘Q and'
        f" open it again), {RUN_AGAIN}.")


def not_restarted(app: str) -> Failure:
    return Failure(
        "not-restarted",
        f"Still no access: {app} has been running since before access was switched on, and"
        " macOS applies it only to an app started after.",
        f"Quit {app} fully (⌘Q, not just its window) and open it again, {RUN_AGAIN}.")


def wrong_app(app: str) -> Failure:
    return Failure(
        "wrong-app",
        f"Still no access, though {app} was restarted. Access goes to the app conscience runs"
        f" inside: here that is {app}, which may not be the one switched on (a terminal inside"
        " VS Code is VS Code, not Terminal).",
        f'In Full Disk Access, switch on "{app}" (add it with + if it is not listed), quit it'
        f" with ⌘Q and open it again, {RUN_AGAIN}.")


def no_contacts() -> Failure:
    return Failure(
        "no-contacts",
        "No Contacts database on this Mac: names may be missing, and people shown by phone"
        " number or email.",
        "If you keep contacts, open the Contacts app once, so it makes its database; then run"
        " `uv run python -m conscience start` again. Otherwise there is nothing to do.")


def no_messages(folder: str) -> Failure:
    return Failure(
        "no-messages",
        f"There is no Messages history on this Mac: no chat.db in {folder}. Full Disk Access"
        " is not what is missing.",
        f"Open Messages, sign in, and let your conversations arrive, {RUN_AGAIN}.")


# --- the copy and the build ----------------------------------------------------------

def copy_stale() -> Failure:
    return Failure(
        "copy-stale",
        "Your messages have changed since the last copy was taken.",
        "To include them: `uv run python -m conscience start --refresh`.")


def build_stale(what: str) -> Failure:
    return Failure(
        "build-stale",
        f"{what} changed since the last build.",
        "Rebuilding from the current copy: nothing to do.")


def little_history(messages: int) -> Failure:
    return Failure(
        "little-history",
        f"Only {messages:,} messages: not enough history for many shapes or summaries yet.",
        "Nothing is wrong; the page shows what there is. If you expected more, Messages may"
        " keep the rest in iCloud: Messages › Settings › iMessage.")


LITTLE_HISTORY = 300


# --- the local model -----------------------------------------------------------------

def summary_failed(step: str, why: str) -> Failure:
    left = ("Summaries already written are kept; any new ones have not been checked."
            if step == "narrate" else "The summaries are written, but have not been checked.")
    return Failure(
        "summary-failed",
        f"`{step}` failed ({why}). {left} The page doesn't need them.",
        "To finish them, run `uv run python -m conscience start` again with the local model"
        " running.")


def model_not_running(host: str, setup: str) -> Failure:
    return Failure(
        "model-not-running",
        f"No local model server is answering at {host}, so summaries are skipped.",
        f"Start `OLLAMA_NO_CLOUD=1 ollama serve` in another window and leave it running. Set"
        f" up once, the only step that downloads: {setup}.")


def model_not_pulled(model: str) -> Failure:
    return Failure(
        "model-not-pulled",
        f"The local model server is running, but {model} is not downloaded.",
        f"With the server running, run once: `ollama pull {model}` (7.6 GB).")


def little_memory(gb: float, needs: int) -> Failure:
    return Failure(
        "little-memory",
        f"This Mac has {gb:.0f} GB of memory; summaries need about {needs} GB and may fail or"
        " be very slow.",
        "Everything else works. To leave the summaries out: `conscience start --no-narrate`.")


# --- the Mac and the setup -----------------------------------------------------------

def intel(machine: str) -> Failure:
    return Failure(
        "intel",
        f"conscience needs a Mac with Apple Silicon: ONNX Runtime has no build for Intel macOS"
        f" (this Python reports {machine}).",
        "On an Apple Silicon Mac, this means the Python running it is an Intel build, under"
        " Rosetta: reinstall uv for arm64, then `uv sync`.")


def old_macos(version: str, needs: int) -> Failure:
    return Failure(
        "old-macos",
        f"conscience needs macOS {needs} or later; this Mac has {version or 'an unknown version'}.",
        "Update macOS in System Settings › General › Software Update.")


def not_offline() -> Failure:
    return Failure(
        "not-offline",
        "UV_OFFLINE is not set, so uv may connect to check its downloads before conscience"
        " starts.",
        "Run `export UV_OFFLINE=1` in this terminal (or add it to your shell profile), then run"
        " the command again.")


def network_blocked(detail: str) -> Failure:
    return Failure(
        "network-blocked",
        f"Something in conscience tried to connect outside this Mac, and the network guard"
        f" stopped it: nothing was sent ({detail}).",
        "This is a bug in conscience: please report it, with the line above. Never switch the"
        " guard off to get past it.")


# Detected and worded where they are, since the check is the message:
#   Ollama app's server, cloud features on, port taken   conscience.narrate.llm.NotPrivate
#   data folder in a synced location                      conscience.doctor.check_data_dir_local
# Not detected yet: a partial history (Messages in iCloud, storage optimised).
# See docs/next-steps.md, section 5.
ELSEWHERE = ("not-private", "synced-folder")
