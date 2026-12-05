"""Made-up message histories of many shapes, to run the pipeline on more than one.

The demo (history.py) is one scripted history: six people, three years, every
relationship written by hand. This writes histories from a handful of
settings instead, so the pipeline can be run on what no one history has: tens
or hundreds of thousands of messages, hundreds of people, a decade on an old
Mac that stored dates in seconds, no Contacts at all or several Contacts
sources, messages that lost their chat, text in other scripts, only group
chats, almost nothing.

Everyone in them is made up. Phone numbers are in ranges kept for fiction
(555-01xx in North America, 020 7946 0xxx in the UK), emails are at
example.com, and the text is drawn from fixed lists. Deterministic: the same
profile and seed write the same history.
"""

import hashlib
import json
import random
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from conscience.demo.chatdb import APPLE_EPOCH, ChatDB
from conscience.demo.contactsdb import ContactsDB
from conscience.demo.history import MARKER, check_folder

DAY, WEEK = 86_400, 604_800
END = 1_767_225_600              # 1 Jan 2026, 00:00 UTC: every history ends here
ME = "+16135550100"

FIRST = ["Ava", "Ben", "Cleo", "Dev", "Eli", "Fern", "Gus", "Hana", "Ines", "Jude", "Kai", "Lena",
         "Milo", "Nora", "Omar", "Pia", "Quinn", "Rosa", "Sol", "Tess", "Uma", "Vic", "Wren", "Yara"]
LAST = ["Abara", "Brook", "Castell", "Dunmore", "Eskildsen", "Farrow", "Gale", "Holloway", "Ito",
        "Jansen", "Kovac", "Lindqvist", "Moreau", "Nakamura", "Okoro", "Pryce", "Quist", "Rourke"]

ENGLISH = [
    "are you around later", "yeah sounds good", "lol", "running ten minutes late sorry",
    "did you see the game", "dinner in Lisbon was unreal", "can you send me that link",
    "happy birthday!!", "I'm at the station now", "we should go back to Montreal this summer",
    "ok", "omw", "that's hilarious", "how did the interview go", "call me when you're free",
    "missed you at the thing", "flight lands at 6", "the new place in Toronto is great",
    "not tonight, tomorrow?", "thank you so much", "haha same", "where are you",
]
INTERNATIONAL = [
    "¿quedamos mañana en Madrid?", "ça marche, à demain", "Schönes Wochenende!", "ありがとう！",
    "明天见", "شكرا جزيلا", "привет, как дела?", "안녕하세요", "obrigado pela ajuda",
    "😂😂😂", "❤️", "👍🏽", "🎉🎉", "नमस्ते", "γεια σου", "dzięki!", "tak, jutro o 8",
    "see you in São Paulo", "Zürich next week?", "lol 😅",
]
SHAPES = ["steady", "faded", "new", "reawakened", "seasonal"]


@dataclass(frozen=True)
class Profile:
    """The settings one history is written from."""
    name: str
    messages: int = 10_000           # roughly: the total is drawn, not fixed
    people: int = 40
    groups: int = 6
    group_size: tuple[int, int] = (3, 8)
    years: int = 4
    seconds_until: int = 0           # dates before this unix time are in seconds; 0 = none
    blob_share: float = 0.3          # share of messages, newer than BLOB_FROM, with text only in the blob
    blob_from: int = 1_735_689_600   # 1 Jan 2025
    contacts_dbs: int = 1            # Contacts databases; 0 = none at all
    in_contacts: float = 0.8         # share of people in Contacts
    unlinked: float = 0.0            # share of direct messages with no chat_message_join row
    international: float = 0.0       # share of text, and of people's numbers, from outside North America
    direct: bool = True              # any one-on-one chats at all
    from_me: float = 0.45
    tapbacks: float = 0.05
    emails: float = 0.15             # share of people who also write from an email address


PROFILES = {p.name: p for p in [
    Profile("typical", messages=50_000, people=120, groups=15, years=6),
    Profile("large", messages=300_000, people=400, groups=40, group_size=(3, 25), years=10),
    Profile("old-mac", messages=20_000, people=60, groups=8, years=12,
            seconds_until=1_577_836_800, blob_share=0.0),          # seconds before 2020
    Profile("all-seconds", messages=8_000, people=25, years=5, seconds_until=END + 1, blob_share=0.0),
    Profile("no-contacts", messages=10_000, contacts_dbs=0, in_contacts=0.0),
    Profile("many-sources", messages=10_000, contacts_dbs=3),
    Profile("unlinked", messages=10_000, unlinked=0.2),
    Profile("international", messages=10_000, international=0.7),
    Profile("groups-only", messages=10_000, groups=12, direct=False),
    Profile("tiny", messages=8, people=1, groups=0, years=1),
    Profile("empty", messages=0, people=0, groups=0, years=1),
]}


def apple(unix: int, profile: Profile) -> int:
    seconds = unix - APPLE_EPOCH
    return seconds if unix < profile.seconds_until else seconds * 1_000_000_000


def _number(n: int, foreign: bool) -> str:
    """The nth made-up number: 555-0101 … 555-0199 across area codes, or London's drama range."""
    if foreign:
        return f"+44 20 7946 0{n % 1000:03d}"
    area = [613, 416, 604, 212, 415, 312, 617, 206][(n // 99) % 8] + 100 * (n // 792)
    return f"+1 {area} 555 01{n % 99 + 1:02d}"


def _raw(number: str) -> str:
    return "+" + "".join(ch for ch in number if ch.isdigit())


def _rate(shape: str, week: int, weeks: int, rng: random.Random) -> float:
    """How active a relationship of this shape is in this week, 0 to 1."""
    at = week / max(weeks - 1, 1)
    if shape == "steady":
        return 1.0
    if shape == "faded":
        return max(0.0, 1.0 - at * 2.5)
    if shape == "new":
        return 1.0 if at > 0.6 else 0.0
    if shape == "reawakened":
        return 0.0 if 0.3 < at < 0.7 else 1.0
    return 1.0 if week % 52 in range(46, 52) else 0.02      # seasonal: around the holidays


def build(data_dir: Path, profile: Profile, seed: int = 11) -> dict:
    """Write the profile's snapshot into `data_dir/snapshots`. Returns counts."""
    check_folder(data_dir, "variety")                 # never over real data
    rng = random.Random(f"{profile.name}/{seed}")
    snap = Path(data_dir) / "snapshots"
    (snap / "contacts").mkdir(parents=True, exist_ok=True)
    chat_db = snap / "chat.db"
    chat_db.unlink(missing_ok=True)
    for old in (snap / "contacts").glob("*.abcddb"):
        old.unlink()
    db = ChatDB(chat_db)
    db.handle(1, ME)

    people = []
    for n in range(profile.people):
        foreign = rng.random() < profile.international
        number = _number(n, foreign)
        email = f"p{n}@example.com" if rng.random() < profile.emails else None
        people.append({"n": n, "number": number, "raw": _raw(number), "email": email,
                       "first": FIRST[n % len(FIRST)], "last": LAST[(n // len(FIRST)) % len(LAST)],
                       "shape": rng.choice(SHAPES), "weight": 1 / (n + 1) ** 0.8,
                       "service": "SMS" if rng.random() < 0.1 else "iMessage"})
    handle = 2
    for p in people:
        p["handle"] = handle
        db.handle(handle, p["raw"], service=p["service"], country="gb" if p["raw"].startswith("+44") else "us")
        handle += 1
        if p["email"]:
            p["email_handle"] = handle
            db.handle(handle, p["email"])
            handle += 1

    chats, chat_id = [], 1                       # (chat id, members, roomname, weight, shape)
    if profile.direct:
        for p in people:
            db.chat(chat_id, 45, [p["handle"]], identifier=p["raw"], service=p["service"])
            chats.append((chat_id, [p], None, p["weight"], p["shape"]))
            chat_id += 1
    for g in range(profile.groups if people else 0):
        size = min(len(people), rng.randint(*profile.group_size))
        members = rng.sample(people, size)
        room = f"chat{rng.randint(10**8, 10**9)}"
        db.chat(chat_id, 43, [m["handle"] for m in members], identifier=room,
                name=None if g % 3 == 0 else f"Group {g + 1}")
        chats.append((chat_id, members, room, 2.0 / (g + 1), rng.choice(SHAPES)))
        chat_id += 1

    weeks = profile.years * 52
    start = END - weeks * WEEK
    plan = []                                    # (chat, week, expected messages)
    for chat in chats:
        for week in range(weeks):
            r = chat[3] * _rate(chat[4], week, weeks, rng)
            if r > 0:
                plan.append((chat, week, r))
    total_rate = sum(r for *_, r in plan) or 1.0
    pool = ENGLISH + (INTERNATIONAL if profile.international else [])
    counts = {"messages": 0, "in_seconds": 0, "in_blob": 0, "unlinked": 0, "tapbacks": 0}
    for (cid, members, room, *_), week, r in plan:
        expected = profile.messages * r / total_rate
        k = int(expected) + (rng.random() < expected - int(expected))
        # Texting comes in conversations: a few messages, minutes apart.
        times, left = [], k
        while left > 0:
            n = min(left, rng.randint(2, 12))
            ts = start + week * WEEK + rng.randint(0, WEEK - 3600)
            for _ in range(n):
                times.append(ts)
                ts += rng.randint(20, 600)
            left -= n
        for ts in times:
            mine = rng.random() < profile.from_me
            who = rng.choice(members)
            text = rng.choice(INTERNATIONAL if profile.international and rng.random() < profile.international
                              else pool)
            in_blob = ts >= profile.blob_from and rng.random() < profile.blob_share
            lost = room is None and not mine and rng.random() < profile.unlinked
            via_email = room is None and who["email"] and rng.random() < 0.2
            h = 0 if mine and room else (who.get("email_handle") if via_email else who["handle"])
            db.message(chat=None if lost else cid, date=apple(ts, profile),
                       text=None if in_blob else text, blob_text=text if in_blob else None,
                       from_me=mine, handle=h, roomname=room, service=who["service"])
            counts["messages"] += 1
            counts["in_seconds"] += ts < profile.seconds_until
            counts["in_blob"] += in_blob
            counts["unlinked"] += lost
            if not mine and rng.random() < profile.tapbacks:
                db.message(chat=cid, date=apple(ts + 40, profile), text=f"Loved “{text}”",
                           from_me=True, handle=0 if room else h, roomname=room, assoc=2000)
                counts["tapbacks"] += 1
    db.conn.execute("ALTER TABLE message ADD COLUMN destination_caller_id TEXT")
    db.conn.execute("UPDATE message SET destination_caller_id = ? WHERE is_from_me = 1", (ME,))
    rows = db.conn.execute("SELECT count(*) FROM message").fetchone()[0]
    db.done()

    listed = [p for p in people if rng.random() < profile.in_contacts]
    for k in range(profile.contacts_dbs):
        c = ContactsDB(snap / "contacts" / f"source{k + 1}.abcddb")
        # Each source holds most people; with several, many people are in more than one.
        for p in listed if k == 0 else [p for p in listed if rng.random() < 0.5]:
            pk = c.contact(f"v-{profile.name}-{k}-{p['n']}", p["first"], p["last"])
            digits = p["raw"][1:]
            c.phone(pk, p["number"] if k == 0 else (f"({digits[1:4]}) {digits[4:7]}-{digits[7:]}"
                                                     if digits.startswith("1") else p["raw"]))
            if p["email"]:
                c.email(pk, p["email"].upper() if k else p["email"])
        c.done()

    manifest = {
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "chat_db": {"source": f"conscience variety history: {profile.name}", "source_mtime": "",
                    "source_wal_mtime": "", "message_rows": rows,
                    "sha256": hashlib.sha256(chat_db.read_bytes()).hexdigest()},
        "contacts_dbs": profile.contacts_dbs,
        "demo": True,
    }
    (snap / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (Path(data_dir) / MARKER).write_text("A made-up message history: `python scripts/variety.py` made"
                                         " this folder and may replace it.\n")
    return {**counts, "rows": rows, "people": profile.people, "groups": profile.groups}


def scaled(profile: Profile, factor: float) -> Profile:
    """The same profile at a fraction of its size, for a quick run."""
    return replace(profile, messages=max(min(profile.messages, 8), int(profile.messages * factor)),
                   people=max(min(profile.people, 1), int(profile.people * factor)),
                   groups=max(1, int(profile.groups * factor)) if profile.groups else 0)
