from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier, Thread
from urllib.request import urlopen

import pytest
from werkzeug.serving import make_server

from app.main import create_app

DATA = b"private example content"
KEY = "ab" * 32


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.delenv("ENCRYPTION_KEY", raising=False)
    return {
        "TESTING": True,
        "SECRET_KEY": KEY,
        "STORAGE_DIR": tmp_path,
        "MAX_FILE_SIZE": 1024,
        "MAX_STORAGE_SIZE": 2048,
        "BASE_URL": "http://localhost:8080",
    }


@pytest.fixture
def app(settings):
    return create_app(settings, background=False)


def upload(client, path="/upload", data=DATA, name="report.txt", hours="2"):
    return client.post(path, data={"file": (BytesIO(data), name), "ttl_hours": hours})


@pytest.mark.parametrize("route", ["/upload", "/api/upload"])
def test_round_trip(app, route, capsys):
    c = app.test_client()
    result = upload(c, route).json
    code = result["access_code"]
    assert result["encrypted"] and len(code) == 32
    assert code not in capsys.readouterr().out
    page = "/d/" + code
    claim = page + "/download"
    assert result["download_url"] == "http://localhost:8080" + page
    assert c.get("/info/" + code).json["size"] == len(DATA)
    assert c.head(page).status_code == c.get(page).status_code == 200
    assert c.head(claim).status_code == c.get(claim).status_code == 405
    assert c.post(claim, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    response = c.post(claim)
    assert response.data == DATA
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Content-Disposition"].startswith("attachment")
    assert c.get(page).status_code == c.post(claim).status_code == 404


def test_persistence_and_encryption(app, settings):
    code = upload(app.test_client()).json["access_code"]
    raw = app.extensions["shares"].path.read_bytes()
    assert all(value not in raw for value in (code.encode(), DATA, b"report.txt"))
    path = f"/d/{code}/download"
    wrong = create_app({**settings, "SECRET_KEY": "cd" * 32}, background=False)
    assert wrong.test_client().post(path).status_code == 503
    restarted = create_app(settings, background=False)
    assert restarted.test_client().post(path).data == DATA


def test_simultaneous_claims(app, settings):
    code = upload(app.test_client()).json["access_code"]
    other = create_app(settings, background=False)
    barrier = Barrier(8)

    def claim(instance):
        with instance.test_client() as client:
            barrier.wait(timeout=5)
            return client.post(f"/d/{code}/download").status_code

    with ThreadPoolExecutor(8) as pool:
        assert sorted(pool.map(claim, [app, other] * 4)) == [200] + [404] * 7


def test_expiry(app, monkeypatch):
    store = app.extensions["shares"]
    code = store.save("test.txt", DATA, 3600)["access_code"]
    monkeypatch.setattr("app.store.time.time", lambda: 4000000000)
    assert store.lookup(code, True) is None
    store.cleanup()
    with store.transaction(False) as db:
        assert db.execute("SELECT COUNT(*) FROM shares").fetchone() == (0,)


@pytest.mark.parametrize("route", ["/api/upload", "/upload"])
def test_policy(app, route):
    c = app.test_client()
    for fields in (
        {"data": b""},
        {"name": "file.exe"},
        {"name": "bad.cmd.txt"},
        {"hours": "0"},
        {"hours": "25"},
        {"hours": "bad"},
    ):
        assert upload(c, route, **fields).status_code == 400
    assert upload(c, route, b"x" * 1025).status_code == 413
    assert upload(c, route, b"x" * 1024).status_code == 200


def test_quota(app):
    c = app.test_client()
    for _ in range(2):
        assert upload(c, data=b"x" * 1024).status_code == 200
    assert upload(c).status_code == 503


def test_limit(app):
    c = app.test_client()
    for i in range(11):
        response = c.post("/upload", headers={"X-Forwarded-For": str(i)})
        assert response.status_code == (429 if i == 10 else 400)


def test_missing_secret(settings):
    with pytest.raises(ValueError):
        create_app({**settings, "SECRET_KEY": ""}, background=False)


def test_http(app):
    server = make_server("127.0.0.1", 0, app)
    worker = Thread(target=server.serve_forever)
    worker.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        with urlopen(base + "/health", timeout=5) as response:
            assert response.status == 200
        with urlopen(base + "/", timeout=5) as response:
            assert b"uploadForm" in response.read()
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


def test_binary_larger_than_multipart_buffer(settings):
    data = bytes(range(256)) * 8192
    settings.update(MAX_FILE_SIZE=len(data), MAX_STORAGE_SIZE=2 * len(data))
    client = create_app(settings, background=False).test_client()
    result = upload(client, data=data, name="binary.bin")
    # Werkzeug spools this multipart request to a temporary file.
    with result, result.request.input_stream:
        assert result.status_code == 200
        code = result.json["access_code"]
    with client.post(f"/d/{code}/download") as download:
        assert download.data == data


def test_corrupt_content_is_never_served(app):
    c = app.test_client()
    code = upload(c).json["access_code"]
    with app.extensions["shares"].transaction() as db:
        db.execute("UPDATE shares SET body=zeroblob(length(body))")
    assert c.post(f"/d/{code}/download").status_code == 503
