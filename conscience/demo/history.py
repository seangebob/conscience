"""M9: a made-up message history that runs every step without anyone's data.

Three years of texts between "you" and people who do not exist, written as a
snapshot laid out exactly as `scripts/snapshot.sh` lays out a real one: a
chat.db, a Contacts database and a manifest. Point CONSCIENCE_DATA_DIR at it and
`ingest`, `resolve`, `graph`, `shape`, `retrieve`, `narrate` and `ground` run
as they would on a real Mac — which is how the tests run the whole pipeline, and how
anyone can try it from a fresh clone.

It is built to exercise what the real data made hard, so each piece is there
for a reason:

  Maya    steady: weekly for three years, on a phone number and an email
          address that Contacts links into one person
  Theo    faded: a roommate, most days, until he moves to Vancouver
  Sam     reawakened: a bandmate, a year of silence, then back
  Priya   new: a coworker from April 2025
  Mom     steady, a few times a week
  Jonah   seasonal: a cousin, only around Thanksgiving, three years running
  a landlord's number that is not in Contacts, a verification-code sender,
  and a climbing group chat with Maya, Theo and Sam

and the two encoding problems the real chat.db has: messages before 2024
store their date in seconds rather than nanoseconds, and from 2025 about a
third keep their text only in `attributedBody`. Tapbacks are mixed in, to be
skipped. Every phone number is in the 555-01xx range reserved for fiction.

Deterministic: the same seed writes the same messages, so the pipeline's
counts on it can be asserted.
"""

import hashlib
import json
import os
import random
from datetime import datetime, timezone
from pathlib import Path

from conscience.demo.chatdb import APPLE_EPOCH, ChatDB
from conscience.demo.contactsdb import ContactsDB

SEED = 7
START = 1_672_617_600            # Mon 2 Jan 2023, 00:00 UTC
WEEKS = 156                      # to the end of December 2025
DAY, WEEK = 86_400, 604_800
NS_FROM = 1_704_067_200          # 1 Jan 2024: dates in nanoseconds from here, seconds before
BLOB_FROM = 1_735_689_600        # 1 Jan 2025: some text only in attributedBody from here
MARKER = "DEMO"                  # a data folder holding this file was made here, and may be replaced


class NotADemoFolder(RuntimeError):
    pass


def is_real_data_folder(path: Path) -> bool:
    """The default data folder, or the one CONSCIENCE_DATA_DIR names."""
    from conscience.db import DEFAULT_DATA_DIR

    real = Path(os.environ.get("CONSCIENCE_DATA_DIR", DEFAULT_DATA_DIR)).expanduser()
    return any(Path(path).expanduser().resolve() == other.resolve() for other in {DEFAULT_DATA_DIR, real})


def check_folder(path: Path, tool: str = "the demo") -> None:
    """Only ever write into an empty folder or one a made-up-history tool made
    (it holds MARKER): never over real data, and never into the real data
    folder, whatever it holds. Call it before writing anything."""
    path = Path(path).expanduser()
    if is_real_data_folder(path):
        raise NotADemoFolder(f"{path} is your real data folder; {tool} needs its own")
    if path.exists() and (not path.is_dir() or any(path.iterdir())) and not (path / MARKER).exists():
        raise NotADemoFolder(f"{path} holds files {tool} did not make; pick an empty folder")

ME = "+16135550100"
MAYA, MAYA_EMAIL = "+16135550101", "maya.chen@example.com"
THEO, PRIYA, SAM, MOM, JONAH = (f"+1613555010{i}" for i in range(2, 7))
LANDLORD, CODES = "+16135550177", "72345"


def day(text: str, hour: int = 19, minute: int = 0) -> int:
    """'2024-06-12' at the given UTC time, as a unix timestamp."""
    d = datetime.strptime(text, "%Y-%m-%d").replace(hour=hour, minute=minute, tzinfo=timezone.utc)
    return int(d.timestamp())


# Scenes: the moments a narration should find. (date, chat, [(who, text), ...]),
# where who is "me", "them" in a direct chat, or a name in the group.
SCENES = [
    ("2023-01-05", "maya", [
        ("them", "ok I finally signed up for the climbing gym on Bank st"),
        ("me", "no way, the one with the bouldering wall?"),
        ("them", "yes!! intro class is thursday at 7, come with me"),
        ("me", "fine but if I fall off the first wall you can't laugh"),
        ("them", "I will absolutely laugh")]),
    ("2023-01-03", "theo", [
        ("them", "landlord says the heat gets fixed thursday"),
        ("me", "he said that two weeks ago"),
        ("them", "I know. I'm buying a space heater, splitting it with you"),
        ("me", "deal, I'll do groceries this week then")]),
    ("2023-01-04", "sam", [
        ("them", "practice moved to saturday, the drummer has a shift"),
        ("me", "saturday works. are we still doing the new song?"),
        ("them", "yeah bring the chords, I only half remember the bridge")]),
    ("2023-06-17", "sam", [
        ("them", "that was the best show we've played, the crowd sang the chorus back"),
        ("me", "I'm still buzzing, my hands are shaking"),
        ("them", "we should book another one before summer ends")]),
    ("2023-07-20", "sam", [
        ("them", "hey so I'm taking the summer job up north, I'll be out of reach a lot"),
        ("me", "that's huge, congrats. the band will survive"),
        ("them", "keep my amp warm")]),
    ("2023-10-07", "jonah", [
        ("them", "thanksgiving at grandma's again, you driving up?"),
        ("me", "yes, leaving saturday morning. you coming from Toronto?"),
        ("them", "train gets in at 4, can you grab me from the station"),
        ("me", "of course, text me when you're close")]),
    ("2024-01-15", "theo", [
        ("them", "I got the job. the one in Vancouver"),
        ("me", "THEO. that's amazing. also oh no, the apartment"),
        ("them", "I know. I start in march, I'll cover february rent"),
        ("me", "we're doing a proper send-off before you go")]),
    ("2024-02-10", "theo", [
        ("them", "packing the last boxes for Vancouver, do you want the good pan"),
        ("me", "obviously I want the good pan"),
        ("them", "it's yours. send-off is saturday at the pub")]),
    ("2024-02-24", "theo", [
        ("them", "landed in Vancouver. it's raining, obviously"),
        ("me", "the apartment is so quiet without you"),
        ("them", "I left you the space heater. call you when I'm settled")]),
    ("2024-06-12", "maya", [
        ("them", "long weekend in Montreal? I found a cheap place near the market"),
        ("me", "yes. I've wanted to go back since the jazz festival"),
        ("them", "booking it tonight, train friday after work"),
        ("me", "I'll make a list of bagel places, this is serious")]),
    ("2024-06-21", "maya", [
        ("them", "on the train to Montreal, there's a guy with a cello in our row"),
        ("me", "this trip is already perfect")]),
    ("2024-06-24", "maya", [
        ("them", "still thinking about that bagel in Montreal"),
        ("me", "best trip this year, no contest")]),
    ("2024-09-18", "sam", [
        ("them", "hey!! long time. I'm back in Ottawa for good"),
        ("me", "Sam! it's been over a year. how was up north?"),
        ("them", "cold, quiet, good money. want to play again? I miss it"),
        ("me", "yes. I kept your amp warm like you asked")]),
    ("2024-10-05", "jonah", [
        ("them", "grandma wants everyone there by 2 this year"),
        ("me", "I'll pick you up at the station again"),
        ("them", "you're the best, I'm bringing the pie this time")]),
    ("2025-03-10", "maya", [
        ("them", "I got the job at the hospital!!"),
        ("me", "Maya!!! I knew you would. celebration dinner this week"),
        ("them", "friday? you pick the place")]),
    ("2025-04-07", "priya", [
        ("them", "hi! it's Priya from the team, Jen gave me your number for the onboarding"),
        ("me", "welcome! let me know if anything in the docs is confusing"),
        ("them", "honestly all of it, can we grab lunch tomorrow?"),
        ("me", "yes, the noodle place downstairs, noon")]),
    ("2025-06-02", "priya", [
        ("them", "they're sending us both to the conference in Toronto next month"),
        ("me", "oh nice, I've never presented before"),
        ("them", "we'll practise the talk on the train")]),
    ("2025-07-14", "priya", [
        ("them", "we did it. the talk went so well"),
        ("me", "you carried the questions part, thank you"),
        ("them", "team dinner when we're back from Toronto")]),
    ("2025-10-04", "jonah", [
        ("them", "third thanksgiving in a row you're my ride, I owe you"),
        ("me", "you owe me pie. train still gets in at 4?"),
        ("them", "4:10, I'll text from Kingston")]),
    ("2025-12-20", "maya", [
        ("them", "are you around over the holidays?"),
        ("me", "here until the 27th, then my mom's"),
        ("them", "climbing on the 23rd then, like old times")]),
    ("2025-12-21", "sam", [
        ("them", "new year's gig is confirmed, we play at 10"),
        ("me", "I'll print the setlist, same order as the fall show")]),
    ("2025-12-22", "priya", [
        ("them", "happy holidays! thanks for making this year at work so much easier"),
        ("me", "same to you, see you in january")]),
    ("2023-02-07", "crew", [
        ("Maya", "tuesday climbing, who's in"),
        ("Theo", "me, but I'm leaving at 9"),
        ("me", "in. Sam?"),
        ("Sam", "can't, band practice. next week")]),
]

# Small talk between the scenes: a relationship's pace, not its story.
FILLER = {
    "maya": [("them", "climbing thursday?"), ("me", "yes, see you at 7"),
             ("them", "I finally sent the V3 on the overhang"), ("me", "about time!!"),
             ("them", "how was your week"), ("me", "long. yours?"),
             ("them", "making soup, want some"), ("me", "always")],
    "theo": [("them", "we're out of milk"), ("me", "I'll grab some"),
             ("them", "are you home for dinner"), ("me", "yeah around 7"),
             ("them", "recycling goes out tonight"), ("me", "on it"),
             ("them", "the heat is off again"), ("me", "of course it is")],
    "sam": [("them", "practice this week?"), ("me", "thursday works"),
            ("them", "did you learn the bridge"), ("me", "mostly"),
            ("them", "found a great old record at the market"), ("me", "bring it thursday")],
    "priya": [("them", "coffee?"), ("me", "five minutes"),
              ("them", "did you see the email about the release"), ("me", "ugh yes"),
              ("them", "lunch at the noodle place?"), ("me", "noon")],
    "mom": [("them", "did you eat"), ("me", "yes mom"),
            ("them", "call me sunday?"), ("me", "sunday evening"),
            ("them", "your aunt says hi"), ("me", "say hi back"),
            ("them", "it snowed again here"), ("me", "stay warm")],
    "jonah": [("them", "what time are you leaving"), ("me", "around 9"),
              ("them", "grandma made the stuffing already"), ("me", "save me some"),
              ("them", "back home, thanks for the ride"), ("me", "anytime")],
    "landlord": [("them", "reminder rent is due on the 1st"), ("me", "sent, thanks"),
                 ("them", "plumber is coming tuesday between 9 and 12"), ("me", "ok")],
    "crew": [("Maya", "climbing tonight?"), ("me", "in"), ("Sam", "maybe, if work ends early"),
             ("Theo", "I'll bring the chalk")],
}

# Weeks (from START) each relationship is active in, and how likely a week is.
ACTIVE = {
    "maya": ([(0, WEEKS)], 0.75),
    "theo": ([(0, 60)], 0.85),
    "sam": ([(0, 29), (89, WEEKS)], 0.7),
    "priya": ([(118, WEEKS)], 0.8),
    "mom": ([(0, WEEKS)], 0.9),
    "jonah": ([(38, 43), (90, 95), (142, 147)], 1.0),
    "landlord": ([(52, 104)], 0.15),
    "crew": ([(4, 60), (89, WEEKS)], 0.5),
}

PEOPLE = {"maya": MAYA, "theo": THEO, "sam": SAM, "priya": PRIYA, "mom": MOM,
          "jonah": JONAH, "landlord": LANDLORD}
GROUP = {"Maya": MAYA, "Theo": THEO, "Sam": SAM}


def apple(unix: int) -> int:
    """chat.db's date: seconds since 2001 on older macOS, nanoseconds since."""
    seconds = unix - APPLE_EPOCH
    return seconds if unix < NS_FROM else seconds * 1_000_000_000


class _Writer:
    def __init__(self, path: Path, rng: random.Random):
        self.db, self.rng, self.counts = ChatDB(path), rng, {"messages": 0, "tapbacks": 0,
                                                             "in_blob": 0, "in_seconds": 0}
        ids = [ME, MAYA, MAYA_EMAIL, THEO, PRIYA, SAM, MOM, JONAH, LANDLORD, CODES]
        self.handle = {h: i for i, h in enumerate(ids, 1)}
        for h, i in self.handle.items():
            self.db.handle(i, h, service="SMS" if h == CODES else "iMessage")
        self.chat = {}
        for n, (name, raw) in enumerate(PEOPLE.items(), 1):
            self.chat[name] = n
            self.db.chat(n, 45, [self.handle[raw]], identifier=raw)
        self.chat["maya_email"] = len(self.chat) + 1
        self.db.chat(self.chat["maya_email"], 45, [self.handle[MAYA_EMAIL]], identifier=MAYA_EMAIL)
        self.chat["codes"] = len(self.chat) + 1
        self.db.chat(self.chat["codes"], 45, [self.handle[CODES]], identifier=CODES, service="SMS")
        self.chat["crew"] = len(self.chat) + 1
        self.db.chat(self.chat["crew"], 43, [self.handle[h] for h in GROUP.values()],
                     identifier="chat8417263", name="Climbing crew")

    def say(self, chat: str, who: str, text: str, ts: int, *, via: str | None = None) -> int:
        """One message. `via` sends a direct message on another of their handles."""
        group = chat == "crew"
        mine = who == "me"
        raw = GROUP[who] if group and not mine else PEOPLE.get(chat, CODES)
        handle = 0 if group and mine else self.handle[via or raw]
        in_blob = ts >= BLOB_FROM and self.rng.random() < 0.35
        rowid = self.db.message(
            chat=self.chat["maya_email" if via == MAYA_EMAIL else chat], date=apple(ts),
            text=None if in_blob else text, blob_text=text if in_blob else None,
            from_me=mine, handle=handle,
            roomname="chat8417263" if group else None)
        self.counts["messages"] += 1
        self.counts["in_blob"] += in_blob
        self.counts["in_seconds"] += ts < NS_FROM
        if not mine and self.rng.random() < 0.08:          # a tapback on what they said
            self.db.message(chat=self.chat["maya_email" if via == MAYA_EMAIL else chat],
                            date=apple(ts + 30), text=f"Liked “{text}”", from_me=True,
                            handle=handle, assoc=2001)
            self.counts["tapbacks"] += 1
        return rowid

    def exchange(self, chat: str, lines: list[tuple[str, str]], ts: int, **kw) -> None:
        for i, (who, text) in enumerate(lines):
            self.say(chat, who, text, ts + i * self.rng.randint(40, 300), **kw)


def _filler(w: _Writer) -> None:
    rng = w.rng
    for chat, (spans, p) in ACTIVE.items():
        pool = FILLER[chat]
        pairs = [pool[i:i + 2] for i in range(0, len(pool), 2)]
        for start, end in spans:
            for week in range(start, end):
                if rng.random() >= p:
                    continue
                for _ in range(rng.randint(1, 3 if chat in ("theo", "jonah") else 2)):
                    ts = START + week * WEEK + rng.randint(0, 6) * DAY + rng.randint(9, 22) * 3600
                    lines = list(rng.choice(pairs))
                    # Maya writes from her email now and then: Contacts says it is her.
                    via = MAYA_EMAIL if chat == "maya" and rng.random() < 0.2 else None
                    w.exchange(chat, lines, ts, via=via)


def _codes(w: _Writer) -> None:
    for k in range(12):
        ts = START + (k * 13 + 3) * WEEK + 11 * 3600
        w.say("codes", "them", f"Your verification code is {w.rng.randint(100000, 999999)}", ts)


def _contacts(path: Path) -> None:
    c = ContactsDB(path)
    for uid, first, last, phone, email, nick in [
        ("demo-maya", "Maya", "Chen", "(613) 555-0101", MAYA_EMAIL, None),
        ("demo-theo", "Theo", "Park", "613-555-0102", None, None),
        ("demo-priya", "Priya", "Nair", "+1 613 555 0103", None, None),
        ("demo-sam", "Sam", "Okafor", "613 555 0104", None, None),
        ("demo-mom", "Mom", None, "(613) 555-0105", None, None),
        ("demo-jonah", "Jonah", "Weiss", "+16135550106", None, "J"),
    ]:
        pk = c.contact(uid, first, last, nickname=nick)
        c.phone(pk, phone)
        if email:
            c.email(pk, email)
    c.done()


def build(data_dir: Path, seed: int = SEED) -> dict:
    """Write the demo snapshot into `data_dir/snapshots`. Returns counts."""
    data_dir = Path(data_dir)
    check_folder(data_dir)                            # never over real data
    snap = data_dir / "snapshots"
    (snap / "contacts").mkdir(parents=True, exist_ok=True)
    chat_db = snap / "chat.db"
    chat_db.unlink(missing_ok=True)
    rng = random.Random(seed)
    w = _Writer(chat_db, rng)
    for date, chat, lines in SCENES:
        w.exchange(chat, lines, day(date, hour=rng.randint(17, 21), minute=rng.randint(0, 59)))
    _filler(w)
    _codes(w)
    # Which address you send from: how ingest knows which handles are yours.
    w.db.conn.execute("ALTER TABLE message ADD COLUMN destination_caller_id TEXT")
    w.db.conn.execute("UPDATE message SET destination_caller_id = ? WHERE is_from_me = 1", (ME,))
    total = w.db.conn.execute("SELECT count(*) FROM message").fetchone()[0]
    w.db.done()
    contacts = snap / "contacts" / "main.abcddb"
    contacts.unlink(missing_ok=True)
    _contacts(contacts)
    manifest = {
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "chat_db": {"source": "conscience demo history", "source_mtime": "", "source_wal_mtime": "",
                    "message_rows": total,
                    "sha256": hashlib.sha256(chat_db.read_bytes()).hexdigest()},
        "contacts_dbs": 1,
        "demo": True,
    }
    (snap / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (data_dir / MARKER).write_text("A made-up message history: `python scripts/demo.py` made"
                                   " this folder and may replace it.\n")
    return {**w.counts, "rows": total}
