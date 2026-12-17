# TempFile Share

Share a file with a single-use link or a 32-character code. The recipient
can preview its name and size before deciding when to download it. No accounts,
third-party fonts or analytics are required. The server can read files: storage
is encrypted at rest, not end-to-end. Use a small, access-controlled deployment.

**One claim per file** · **1–24 hours** · **100 MiB default limit** · **MIT**

## Try it with Docker Compose

```sh
git clone https://github.com/TheMille-Dev/tempfile-share.git
cd tempfile-share
cp .env.example .env
openssl rand -hex 32
```

Paste the generated key into `SECRET_KEY` in `.env`. Keep it private and stable
across restarts. Then run `docker compose up --build -d` and open
[localhost:8080](http://localhost:8080). The default port is bound to loopback.
Use this exact origin in your browser. For a different hostname or port, set
`BASE_URL` first so browser submissions and the generated links agree.

1. Choose a file or drop it into the upload area. Set an expiry in whole hours.
2. Copy the link or send the code privately. Anyone who receives it can claim the file.
3. Open the link or paste the code on the home page. Previewing is safe.
4. Choose **Download file** when ready. Starting the download consumes the link,
   even if the transfer is interrupted. A later request returns HTTP 404.

## Local development

Use Python 3.14 and an activated virtual environment. Install dependencies with
`python -m pip install -r requirements.txt`. Direct Python runs read environment
variables from the shell. Compose reads `.env` automatically.

**PowerShell**

```powershell
$env:SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
python -m app.main
```

**Linux or macOS**

```sh
export SECRET_KEY="$(openssl rand -hex 32)"
python -m app.main
```

These examples generate a fresh development key. Reuse your existing key
when restarting with pending shares. Visit `http://localhost:8080` or change
`BASE_URL` to the exact origin you use. The Flask server is for local testing
only. On Linux, run Gunicorn behind an HTTPS reverse proxy for deployment:

```sh
gunicorn --bind 127.0.0.1:8080 --threads 2 --timeout 120 'app.main:create_app()'
```

## HTTP API

```sh
curl -F "file=@report.pdf" -F "ttl_hours=2" http://localhost:8080/api/upload
```

The JSON response contains `access_code`, `download_url`, `original_name`,
`size` in bytes, `expires_at` in UTC and `encrypted`. Use the returned code in
place of CODE below.

| Method | Path | Effect |
| --- | --- | --- |
| POST | `/upload` or `/api/upload` | Accept one multipart file and optional ttl_hours |
| GET | `/d/CODE` | Preview in the browser |
| GET | `/info/CODE` | Read metadata as JSON |
| POST | `/d/CODE/download` | Claim bytes once as an attachment |
| GET | `/health` | Check SQLite access and authenticate one live file label, if any |

```sh
curl --fail http://localhost:8080/info/CODE
curl --fail -X POST http://localhost:8080/d/CODE/download -o received.pdf
```

Uploads return 400 for invalid input (including duplicate `ttl_hours`), 413
for excessive size, 429 with `Retry-After` in seconds for rate limits, and 503
for exhausted storage or unavailable data. Browser POSTs from another origin
receive 403. Non-browser clients do not need to supply browser headers.
Do not automatically retry downloads: the server may have committed the claim.

## Operating the service

| Setting | Default | Meaning |
| --- | --- | --- |
| SECRET_KEY | Required | 32 random bytes as 64 hex digits |
| BASE_URL | http://localhost:8080 | Exact HTTP(S) origin without a path; use ASCII hostnames |
| MAX_FILE_SIZE | 104857600 | Maximum file bytes |
| MAX_STORAGE_SIZE | 1073741824 | Total live payload bytes |
| MAX_ACTIVE_SHARES | 10000 | Maximum number of live files, independent of byte quota |
| DEFAULT_TTL / MAX_TTL | 3600 / 86400 | Whole hours expressed in seconds |
| CLEANUP_INTERVAL | 300 | Seconds between expiry sweeps |

SQLite stores encrypted shares under `storage/` or the configured `STORAGE_DIR`.
Compose uses a named volume, a read-only container filesystem and a temporary
`/tmp` mount. Use a single host with a local filesystem. Never place the
database under `static/`. Keep file sizes below both your process memory
budget and the SQLite row limit. For larger uploads, adjust proxy limits too.

The encrypted body is written directly into a SQLite BLOB in the same
transaction as the quota check. A failed write rolls back the allocation.
This avoids extra whole-file copies but is **not streaming**: the server
still holds plaintext and ciphertext while processing a file. Budget for
at least twice the maximum file size per concurrent transfer, plus worker
and database overhead. Verify actual memory use under your expected load.

For Linux installations the example [systemd unit](tempfile-share.service)
expects the checkout and virtual environment under `/opt/tempfile-share`
and a protected `/etc/tempfile-share.env`. The [Nginx snippet](nginx.conf)
belongs inside an existing HTTPS server block.

### Before accepting uploads

1. Restrict access at the network or proxy layer. Use HTTPS, the exact
   `BASE_URL`, and a key shared only by the workers on this deployment.
2. Check `GET /health`, upload a disposable file, then restart with the same
   volume and key. Preview and download it, compare the bytes, and confirm
   the next request returns 404. Verify that logs contain no access codes.
3. Monitor free disk and memory separately. Readiness is not a full integrity
   scan or a capacity check. A full volume may still serve existing files.

**Key changes:** Stop new uploads first. Let active links expire or be claimed,
then replace the key on all workers together. A 503 on `/health` after a
restart can mean the key is wrong. Restore the original key and volume before
accepting more files. Do not delete the database to clear the error.

**Upgrading from the original version** — Wait for active shares to finish.
Legacy in-memory codes cannot be imported. Review old storage separately for
leftover files. Update download clients to use POST. The v2 Compose volume
is separate from legacy storage.

Read [Security and limitations](SECURITY.md) before sharing outside localhost.

## Tests

```sh
python -m pip install pytest
python -m pytest -q
```

Tests use temporary databases and cover simultaneous claims, restart recovery,
expiry, encryption failures, quota races, key changes, browser-origin checks,
upload limits and binary round trips. CI also starts and restarts the Compose
service and compares an actual single-use download with the uploaded bytes.

[MIT license](LICENSE)
