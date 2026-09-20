"""Build synthetic AddressBook (.abcddb) files with the real schema's shape."""

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE Z_PRIMARYKEY (Z_ENT INTEGER PRIMARY KEY, Z_NAME TEXT);
CREATE TABLE ZABCDRECORD (Z_PK INTEGER PRIMARY KEY, Z_ENT INTEGER, ZUNIQUEID TEXT,
    ZFIRSTNAME TEXT, ZLASTNAME TEXT, ZNICKNAME TEXT, ZORGANIZATION TEXT);
CREATE TABLE ZABCDPHONENUMBER (Z_PK INTEGER PRIMARY KEY, ZOWNER INTEGER, ZFULLNUMBER TEXT,
    ZLABEL TEXT, ZCOUNTRYCODE TEXT);
CREATE TABLE ZABCDEMAILADDRESS (Z_PK INTEGER PRIMARY KEY, ZOWNER INTEGER, ZADDRESS TEXT,
    ZLABEL TEXT);
CREATE TABLE ZABCDMESSAGINGADDRESS (Z_PK INTEGER PRIMARY KEY, ZOWNER INTEGER, ZADDRESS TEXT,
    ZLABEL TEXT, ZSERVICE TEXT);
INSERT INTO Z_PRIMARYKEY VALUES (19, 'ABCDGroup'), (22, 'ABCDContact'), (24, 'ABCDInfo');
"""

CONTACT_ENT, GROUP_ENT = 22, 19


class ContactsDB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.conn = sqlite3.connect(self.path)
        self.conn.executescript(SCHEMA)
        self._next = 1

    def contact(self, uid: str, first: str | None = None, last: str | None = None,
                nickname: str | None = None, organization: str | None = None,
                entity: int = CONTACT_ENT) -> int:
        pk = self._next
        self._next += 1
        self.conn.execute("INSERT INTO ZABCDRECORD VALUES (?, ?, ?, ?, ?, ?, ?)",
                          (pk, entity, uid, first, last, nickname, organization))
        return pk

    def phone(self, owner: int, number: str, label: str | None = "_$!<Mobile>!$_"):
        self.conn.execute(
            "INSERT INTO ZABCDPHONENUMBER (ZOWNER, ZFULLNUMBER, ZLABEL) VALUES (?, ?, ?)",
            (owner, number, label))

    def email(self, owner: int, address: str, label: str | None = "_$!<Home>!$_"):
        self.conn.execute(
            "INSERT INTO ZABCDEMAILADDRESS (ZOWNER, ZADDRESS, ZLABEL) VALUES (?, ?, ?)",
            (owner, address, label))

    def messaging(self, owner: int, address: str, service: str,
                  label: str | None = None):
        self.conn.execute(
            "INSERT INTO ZABCDMESSAGINGADDRESS (ZOWNER, ZADDRESS, ZLABEL, ZSERVICE)"
            " VALUES (?, ?, ?, ?)",
            (owner, address, label, service))

    def done(self) -> Path:
        self.conn.commit()
        self.conn.close()
        return self.path
