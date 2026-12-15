"""Encrypted shares on one local SQLite volume."""

import hashlib
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def digest(code):
    return hashlib.sha256(code.encode()).digest()


def metadata(name, size, expiry):
    return {
        "original_name": name,
        "size": size,
        "encrypted": True,
        "expires_at": datetime.fromtimestamp(expiry, UTC).isoformat(),
    }


class Store:
    def __init__(self, directory, key, capacity):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / "shares.sqlite3"
        self.cipher = AESGCM(key)
        self.capacity = capacity
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS shares (
                id BLOB PRIMARY KEY, expires INTEGER NOT NULL,
                size INTEGER NOT NULL, label BLOB NOT NULL, body BLOB NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS expiry ON shares(expires)")
        self.cleanup()

    @contextmanager
    def transaction(self, write=True):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def cleanup(self):
        with self.transaction() as db:
            db.execute("DELETE FROM shares WHERE expires <= ?", (time.time(),))

    def seal(self, data, context):
        nonce = secrets.token_bytes(12)
        return nonce + self.cipher.encrypt(nonce, data, context)

    def unseal(self, data, context):
        return self.cipher.decrypt(data[:12], data[12:], context)

    def save(self, name, data, ttl):
        code = secrets.token_urlsafe(24)
        ident = digest(code)
        expiry = int(time.time()) + ttl
        size = len(data)
        context = ident + expiry.to_bytes(8, "big") + size.to_bytes(8, "big")
        label = self.seal(name.encode(), context + b"name")
        body = self.seal(data, context + b"body")
        with self.transaction() as db:
            db.execute("DELETE FROM shares WHERE expires <= ?", (time.time(),))
            used = db.execute("SELECT COALESCE(SUM(size),0) FROM shares").fetchone()[0]
            if used + size > self.capacity:
                return None
            db.execute(
                "INSERT INTO shares VALUES (?,?,?,?,?)",
                (ident, expiry, size, label, body),
            )
        return dict(access_code=code, **metadata(name, size, expiry))

    def lookup(self, code, consume=False):
        ident = digest(code)
        # A writer reserves the claim before reading. Authentication failure rolls back.
        with self.transaction(write=consume) as db:
            row = db.execute(
                "SELECT expires,size,label FROM shares WHERE id=?", (ident,)
            ).fetchone()
            if not row or row[0] <= time.time():
                return None
            expiry, size, label = row
            context = ident + expiry.to_bytes(8, "big") + size.to_bytes(8, "big")
            info = metadata(
                self.unseal(label, context + b"name").decode(), size, expiry
            )
            if consume:
                body = db.execute(
                    "SELECT body FROM shares WHERE id=?", (ident,)
                ).fetchone()[0]
                info["data"] = self.unseal(body, context + b"body")
                db.execute("DELETE FROM shares WHERE id=?", (ident,))
            return info
