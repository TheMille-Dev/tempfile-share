# TempFile Share

Share a file with a single-use link or a 32-character code. The recipient
can preview its name and size before deciding when to download it. No accounts,
third-party fonts or analytics are required.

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
when restarting with pending shares. Use Gunicorn behind HTTPS for deployment.
The Flask development server is for local testing only.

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
| GET | `/health` | Check application and database availability |

```sh
curl --fail http://localhost:8080/info/CODE
curl --fail -X POST http://localhost:8080/d/CODE/download -o received.pdf
```

Uploads return 400 for invalid input, 413 for excessive size, 429 for the
upload rate limit and 503 for exhausted storage or unavailable data.

## Operating the service

| Setting | Default | Meaning |
| --- | --- | --- |
| SECRET_KEY | Required | 32 random bytes as 64 hex digits |
| BASE_URL | http://localhost:8080 | Public origin used in links |
| MAX_FILE_SIZE | 104857600 | Maximum file bytes |
| MAX_STORAGE_SIZE | 1073741824 | Total live payload bytes |
| DEFAULT_TTL / MAX_TTL | 3600 / 86400 | Whole hours expressed in seconds |
| CLEANUP_INTERVAL | 300 | Seconds between expiry sweeps |

SQLite stores encrypted shares under `storage/` or the configured `STORAGE_DIR`.
Compose uses a named volume. Use a single host with a local filesystem.
For Linux installations the example [systemd unit](tempfile-share.service)
expects the checkout and virtual environment under `/opt/tempfile-share`
and a protected `/etc/tempfile-share.env`. The [Nginx snippet](nginx.conf)
belongs inside an existing HTTPS server block.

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
expiry, encryption failures, upload limits and binary round trips.

[MIT license](LICENSE)
