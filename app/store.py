"""Encrypted shares on one local SQLite volume."""

import hashlib
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

NONCE_BYTES = 12
TAG_BYTES = 16
SEALED_OVERHEAD = NONCE_BYTES + TAG_BYTES


def digest(code):
    return hashlib.sha256(code.encode()).digest()


def binding(ident, expiry, size):
    """Check persisted metadata bounds before encoding the original v2 context."""
    if (
        not isinstance(ident, bytes)
        or len(ident) != 32
        or not isinstance(expiry, int)
        or not 0 <= expiry <= 253402300799  # Last UTC second of year 9999.
        or not isinstance(size, int)
        or size <= 0
    ):
        raise InvalidTag
    return ident + expiry.to_bytes(8, "big") + size.to_bytes(8, "big")


def metadata(name, size, expiry):
    return {
        "original_name": name,
        "size": size,
        "encrypted": True,
        "expires_at": datetime.fromtimestamp(expiry, UTC).isoformat(),
    }


class Store:
    def __init__(self, directory, key, capacity, max_shares, max_file_size):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / "shares.sqlite3"
        self.cipher = AESGCM(key)
        self.capacity = capacity
        self.max_shares = max_shares
        with self.transaction() as db:
            # Leave room for metadata, the authentication tag and row encoding.
            if max_file_size + 4096 > db.getlimit(sqlite3.SQLITE_LIMIT_LENGTH):
                raise ValueError("MAX_FILE_SIZE exceeds this SQLite build's row limit.")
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
        # Same v2 layout (nonce, ciphertext, tag), without a file-sized concatenation.
        nonce = secrets.token_bytes(NONCE_BYTES)
        output = bytearray(len(data) + SEALED_OVERHEAD)
        output[:NONCE_BYTES] = nonce
        self.cipher.encrypt_into(nonce, data, context, memoryview(output)[NONCE_BYTES:])
        return output

    def unseal(self, data, context):
        if not isinstance(data, (bytes, bytearray)) or len(data) < SEALED_OVERHEAD:
            raise InvalidTag
        return self.cipher.decrypt(
            data[:NONCE_BYTES], memoryview(data)[NONCE_BYTES:], context
        )

    def verify_key(self, db, now):
        """Read one live label, never a body. Existing v2 databases need no migration."""
        row = db.execute(
            "SELECT id,expires,size,label FROM shares "
            "WHERE expires > ? ORDER BY expires LIMIT 1",
            (now,),
        ).fetchone()
        if row:
            ident, expiry, size, label = row
            self.unseal(label, binding(ident, expiry, size) + b"name")

    def save(self, name, data, ttl):
        code = secrets.token_urlsafe(24)
        ident = digest(code)
        expiry = int(time.time()) + ttl
        size = len(data)
        context = binding(ident, expiry, size)
        label = self.seal(name.encode(), context + b"name")
        body = self.seal(data, context + b"body")
        with self.transaction() as db:
            now = time.time()
            db.execute("DELETE FROM shares WHERE expires <= ?", (now,))
            # Check and insert under the same writer lock, also after a key change.
            self.verify_key(db, now)
            count, used = db.execute(
                "SELECT COUNT(*), COALESCE(SUM(size),0) FROM shares"
            ).fetchone()
            if count >= self.max_shares or used + size > self.capacity:
                return None
            # Keep the allocation and write in this transaction. A failed write
            # rolls back the placeholder; readers cannot observe partial data.
            rowid = db.execute(
                "INSERT INTO shares VALUES (?,?,?,?,zeroblob(?))",
                (ident, expiry, size, label, len(body)),
            ).lastrowid
            with db.blobopen("shares", "body", rowid) as blob:
                blob.write(body)
        return dict(access_code=code, **metadata(name, size, expiry))

    def lookup(self, code, consume=False):
        ident = digest(code)
        # A writer reserves the claim before reading. Authentication failure rolls back.
        with self.transaction(write=consume) as db:
            row = db.execute(
                "SELECT rowid,expires,size,label FROM shares WHERE id=?", (ident,)
            ).fetchone()
            if not row:
                return None
            rowid, expiry, size, label = row
            context = binding(ident, expiry, size)
            if expiry <= time.time():
                return None
            info = metadata(
                self.unseal(label, context + b"name").decode(), size, expiry
            )
            if consume:
                with db.blobopen("shares", "body", rowid, readonly=True) as blob:
                    if len(blob) != size + SEALED_OVERHEAD:
                        raise InvalidTag
                    info["data"] = self.unseal(blob.read(), context + b"body")
                db.execute("DELETE FROM shares WHERE id=?", (ident,))
            return info
