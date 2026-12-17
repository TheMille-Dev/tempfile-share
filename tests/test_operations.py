"""Operational behavior through the same HTTP handlers used in deployment."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from threading import Barrier

import pytest

from app.main import create_app
from app.security import UploadLimit


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.delenv("ENCRYPTION_KEY", raising=False)
    return {
        "TESTING": True,
        "BASE_URL": "https://Share.Example.org:443/",
        "SECRET_KEY": "ab" * 32,
        "STORAGE_DIR": tmp_path,
        "MAX_ACTIVE_SHARES": 1,
        "MAX_FILE_SIZE": 1024,
        "MAX_STORAGE_SIZE": 2048,
    }


def send(client, *, headers=None, **extra):
    return client.post(
        "/api/upload",
        headers=headers,
        data={"file": (BytesIO(b"sample"), "notes.txt"), **extra},
    )


def test_public_origin_and_browser_posts(settings):
    client = create_app(settings, background=False).test_client()
    origin = "https://share.example.org"
    headers = {"Origin": origin, "Sec-Fetch-Site": "same-origin"}
    assert (
        send(client, headers={"Origin": "https://other.example.org"}).status_code == 403
    )
    response = send(client, headers=headers)
    assert response.status_code == 200
    code = response.json["access_code"]
    assert response.json["download_url"] == f"{origin}/d/{code}"
    preview = client.get(f"/d/{code}")
    assert preview.headers["Referrer-Policy"] == "no-referrer"
    assert "noindex" in preview.headers["X-Robots-Tag"]
    assert response.json["expires_at"].encode() in preview.data
    path = f"/d/{code}/download"
    for blocked in (
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "https://other.example.org"},
        {"Origin": "null"},
    ):
        assert client.post(path, headers=blocked).status_code == 403
    # Some browsers suppress the form origin under no-referrer.
    assert client.post(path, headers={**headers, "Origin": "null"}).data == b"sample"
    assert client.post(path, headers=headers).status_code == 404


@pytest.mark.parametrize(
    "origin",
    [
        "https://name@example.org",
        "https://example.org:invalid",
        "https://example.org:65536",
        "https://example.org:0",
        "https://example.org/subdirectory",
        "https://example.org?x=1",
        "https://exam ple.org",
    ],
)
def test_invalid_origins_fail_at_startup(settings, origin):
    with pytest.raises(ValueError, match="BASE_URL"):
        create_app({**settings, "BASE_URL": origin}, background=False)


def test_ipv6_origin(settings):
    url = "http://[::1]:8080"
    app = create_app({**settings, "BASE_URL": url}, background=False)
    assert send(app.test_client()).json["download_url"].startswith(url + "/d/")


def test_invalid_storage_configuration(settings):
    static = Path(__file__).resolve().parents[1] / "static"
    for overrides in (
        {"STORAGE_DIR": static / "files"},
        {"MAX_ACTIVE_SHARES": 0},
        {"MAX_FILE_SIZE": 2**32, "MAX_STORAGE_SIZE": 2**33},
    ):
        with pytest.raises(ValueError):
            create_app({**settings, **overrides}, background=False)


def test_count_quota_is_atomic_and_released_by_claim(settings):
    apps = [create_app(settings, background=False) for _ in range(2)]
    barrier = Barrier(2)

    def upload(app):
        with app.test_client() as client:
            barrier.wait(timeout=5)
            return send(client)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(upload, apps))
    assert sorted(result.status_code for result in results) == [200, 503]
    code = next(
        result.json["access_code"] for result in results if result.status_code == 200
    )
    client = apps[0].test_client()
    assert client.post(f"/d/{code}/download").data == b"sample"
    assert send(client).status_code == 200


def test_expiry_releases_capacity_before_background_cleanup(settings, monkeypatch):
    client = create_app(settings, background=False).test_client()
    first = send(client, ttl_hours="1").json["access_code"]
    assert send(client).status_code == 503
    monkeypatch.setattr("app.store.time.time", lambda: 4_000_000_000)
    assert send(client).status_code == 200
    assert client.get("/info/" + first).status_code == 404


def test_wrong_key_fails_readiness_and_preserves_pending_data(settings, caplog):
    valid = create_app(settings, background=False).test_client()
    result = send(valid).json
    code = result["access_code"]
    wrong = create_app(
        {**settings, "SECRET_KEY": "cd" * 32, "MAX_ACTIVE_SHARES": 10},
        background=False,
    ).test_client()
    for response in (wrong.get("/health"), send(wrong), wrong.get("/info/" + code)):
        assert response.status_code == 503
        assert response.json == {"error": "Storage unavailable."}
    preview = wrong.get("/d/" + code)
    assert preview.status_code == 503 and preview.mimetype == "text/html"
    assert b"Storage unavailable." in preview.data
    assert code not in caplog.text
    assert valid.get("/health").status_code == 200
    assert valid.post(f"/d/{code}/download").data == b"sample"
    # A maintenance rotation to a new key is allowed after draining the volume.
    assert wrong.get("/health").status_code == send(wrong).status_code == 200


def test_invalid_ttl_is_rejected_without_using_a_slot(settings):
    client = create_app(settings, background=False).test_client()
    for value in (["1", "2"], "2.5", "1_0", ""):
        assert send(client, ttl_hours=value).status_code == 400
    assert send(client).status_code == 200


def test_upload_limit_reports_retry_after_and_recovers(settings, monkeypatch):
    client = create_app(settings, background=False).test_client()
    now = 100.0
    monkeypatch.setattr("app.security.time.monotonic", lambda: now)
    for _ in range(10):
        assert client.post("/upload").status_code == 400
    now += 58.2
    limited = client.post("/upload")
    assert limited.status_code == 429 and limited.headers["Retry-After"] == "2"
    now += 1.8
    assert send(client).status_code == 200


def test_window_eviction_keeps_recent_clients(monkeypatch):
    now = 100.0
    monkeypatch.setattr("app.security.time.monotonic", lambda: now)
    limit = UploadLimit()
    assert limit.retry_after("first") == 0
    now += 1
    for _ in range(10):
        assert limit.retry_after("second") == 0
    assert limit.retry_after("first") == 0
    now += 59
    assert limit.retry_after("second") == 1
    assert "first" not in limit.windows


def test_unexpected_error_does_not_log_the_code(settings, monkeypatch, caplog):
    app = create_app({**settings, "TESTING": False}, background=False)
    client = app.test_client()
    code = send(client).json["access_code"]

    def fail(*args):
        raise RuntimeError("unavailable")

    monkeypatch.setattr(app.extensions["shares"], "lookup", fail)
    response = client.get("/info/" + code)
    assert response.status_code == 500
    assert "Unhandled RuntimeError in file_info" in caplog.text
    assert code not in caplog.text


def test_interrupted_blob_write_does_not_consume_a_slot(settings, monkeypatch):
    app = create_app(settings, background=False)
    client = app.test_client()
    store = app.extensions["shares"]
    transaction = store.transaction

    class InterruptedWrite:
        def __init__(self, db):
            self.execute = db.execute
            self.db = db

        def blobopen(self, table, column, rowid):
            with self.db.blobopen(table, column, rowid) as blob:
                blob.write(b"partial")
            raise sqlite3.OperationalError("simulated storage interruption")

    @contextmanager
    def interrupted():
        with transaction() as db:
            yield InterruptedWrite(db)

    with monkeypatch.context() as patch:
        patch.setattr(store, "transaction", interrupted)
        assert send(client).status_code == 503
    assert client.get("/health").status_code == 200
    assert send(client).status_code == 200


def test_incomplete_blob_is_not_consumed(settings):
    app = create_app(settings, background=False)
    client = app.test_client()
    code = send(client).json["access_code"]
    store = app.extensions["shares"]
    with store.transaction() as db:
        body = db.execute("SELECT body FROM shares").fetchone()[0]
        db.execute("UPDATE shares SET body=?", (body[:-1],))
    claim = f"/d/{code}/download"
    assert client.post(claim).status_code == 503
    with store.transaction() as db:
        assert db.execute("UPDATE shares SET body=?", (body,)).rowcount == 1
    assert client.post(claim).data == b"sample"
    assert client.post(claim).status_code == 404
