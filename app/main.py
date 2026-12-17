"""TempFile Share application factory."""

import logging
import os
import re
import sqlite3
import threading
import time
from io import BytesIO
from pathlib import Path

from cryptography.exceptions import InvalidTag
from flask import Flask, Request, abort, render_template, request, send_file
from werkzeug.exceptions import HTTPException, ServiceUnavailable, TooManyRequests

from .security import UploadLimit, normalize_origin, safe_name
from .store import Store

ROOT = Path(__file__).resolve().parents[1]


class ShareApp(Flask):
    def log_exception(self, exc_info):
        # The default Flask exception message includes the full request path.
        self.logger.error(
            "Unhandled %s in %s", exc_info[0].__name__, request.endpoint or "routing"
        )


class MemoryRequest(Request):
    # Avoid Werkzeug's multipart spooling of plaintext file parts to disk.
    def _get_file_stream(self, *args, **kwargs):
        return BytesIO()


def create_app(settings=None, *, background=True):
    app = ShareApp(
        __name__,
        template_folder=str(ROOT / "templates"),
        static_folder=str(ROOT / "static"),
    )
    app.request_class = MemoryRequest
    cfg = app.config
    cfg.update(
        SECRET_KEY=os.getenv("SECRET_KEY", ""),
        STORAGE_DIR=os.getenv("STORAGE_DIR", ROOT / "storage"),
        BASE_URL=os.getenv("BASE_URL", "http://localhost:8080"),
        MAX_FORM_PARTS=3,
        MAX_FORM_MEMORY_SIZE=128 * 1024,
    )
    for key, default in {
        "MAX_FILE_SIZE": 104857600,
        "MAX_STORAGE_SIZE": 1073741824,
        "MAX_ACTIVE_SHARES": 10000,
        "DEFAULT_TTL": 3600,
        "MAX_TTL": 86400,
        "CLEANUP_INTERVAL": 300,
    }.items():
        cfg[key] = int(os.getenv(key, default))
    cfg.update(settings or {})
    key = os.getenv("ENCRYPTION_KEY") or cfg["SECRET_KEY"]
    if not isinstance(key, str) or not re.fullmatch("[a-fA-F0-9]{64}", key):
        raise ValueError("Set SECRET_KEY to 32 random bytes encoded as 64 hex digits.")
    cfg["BASE_URL"] = normalize_origin(cfg["BASE_URL"])
    directory = Path(cfg["STORAGE_DIR"]).resolve()
    if directory.is_relative_to(Path(app.static_folder).resolve()):
        raise ValueError("STORAGE_DIR must be outside the static directory.")
    if not (3600 <= cfg["DEFAULT_TTL"] <= cfg["MAX_TTL"] <= 86400) or any(
        cfg[k] % 3600 for k in ("DEFAULT_TTL", "MAX_TTL")
    ):
        raise ValueError("Use whole hours between 3600 and 86400 seconds.")
    if (
        not 0 < cfg["MAX_FILE_SIZE"] <= cfg["MAX_STORAGE_SIZE"]
        or cfg["MAX_ACTIVE_SHARES"] < 1
        or not 1 <= cfg["CLEANUP_INTERVAL"] <= threading.TIMEOUT_MAX
    ):
        raise ValueError("Invalid size or cleanup limits.")
    cfg["MAX_CONTENT_LENGTH"] = cfg["MAX_FILE_SIZE"] + 65536
    store = Store(
        directory,
        bytes.fromhex(key),
        capacity=cfg["MAX_STORAGE_SIZE"],
        max_shares=cfg["MAX_ACTIVE_SHARES"],
        max_file_size=cfg["MAX_FILE_SIZE"],
    )
    app.extensions["shares"] = store
    limiter = UploadLimit()

    def clean():
        while True:
            time.sleep(cfg["CLEANUP_INTERVAL"])
            try:
                store.cleanup()
            except sqlite3.Error:
                app.logger.warning("Cleanup failed. Retrying next interval.")

    if background:
        threading.Thread(target=clean, daemon=True).start()

    @app.before_request
    def check_browser_post():
        if request.method != "POST":
            return
        site = request.headers.get("Sec-Fetch-Site")
        origin = request.headers.get("Origin")
        if site in ("cross-site", "same-site"):
            abort(403, "Use the original sharing site to submit this request.")
        # A no-referrer form navigation can send Origin: null. Only accept that
        # browser case with a positive same-origin signal. CLI clients need neither.
        if (
            origin is not None
            and origin != cfg["BASE_URL"]
            and not (origin == "null" and site == "same-origin")
        ):
            abort(403, "Open the sharing site at its configured address.")

    @app.after_request
    def headers(response):
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "X-Robots-Tag": "noindex, nofollow, noarchive",
                "Cross-Origin-Resource-Policy": "same-origin",
                "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
            }
        )
        return response

    @app.get("/")
    def index():
        return render_template(
            "index.html",
            max_size=cfg["MAX_FILE_SIZE"],
            max_ttl_hours=cfg["MAX_TTL"] // 3600,
            default_ttl_hours=cfg["DEFAULT_TTL"] // 3600,
            base_url=cfg["BASE_URL"],
        )

    @app.post("/upload")
    @app.post("/api/upload")
    def upload():
        wait = limiter.retry_after(request.remote_addr)
        if wait:
            raise TooManyRequests(
                description=f"Upload limit reached. Try again in {wait} seconds.",
                retry_after=wait,
            )
        files = list(request.files.items(multi=True))
        if len(files) != 1 or files[0][0] != "file":
            abort(400, "Select one file.")
        ttl_values = request.form.getlist("ttl_hours")
        if len(ttl_values) > 1:
            abort(400, "Specify an expiration only once.")
        if ttl_values:
            if not re.fullmatch("[0-9]{1,2}", ttl_values[0]):
                abort(400, "Use whole hours.")
            hours = int(ttl_values[0])
        else:
            hours = cfg["DEFAULT_TTL"] // 3600
        if not 1 <= hours <= cfg["MAX_TTL"] // 3600:
            abort(400, "Expiration outside the allowed range.")
        file = files[0][1]
        data = file.read(cfg["MAX_FILE_SIZE"] + 1)
        file.close()
        if len(data) > cfg["MAX_FILE_SIZE"]:
            abort(413)
        name = safe_name(file.filename or "", data)
        if not data or not name:
            abort(400, "Empty file or unsupported filename or file type.")
        info = store.save(name, data, hours * 3600)
        if not info:
            abort(503, "Storage capacity reached.")
        return {**info, "download_url": f"{cfg['BASE_URL']}/d/{info['access_code']}"}

    def lookup(code, consume=False):
        if re.fullmatch("[A-Za-z0-9_-]{32}", code):
            info = store.lookup(code, consume)
            if info:
                return info
        abort(404, "Link unavailable. It may have expired or already been used.")

    @app.get("/d/<code>")
    def download_page(code):
        return render_template("download.html", access_code=code, **lookup(code))

    @app.post("/d/<code>/download")
    def download_file(code):
        info = lookup(code, True)
        return send_file(
            BytesIO(info["data"]),
            as_attachment=True,
            download_name=info["original_name"],
            mimetype="application/octet-stream",
            conditional=False,
            etag=False,
        )

    @app.get("/info/<code>")
    def file_info(code):
        return lookup(code)

    @app.get("/health")
    def health():
        with store.transaction(write=False) as db:
            store.verify_key(db, time.time())
        return {"status": "healthy", "encryption_enabled": True}

    @app.errorhandler(InvalidTag)
    @app.errorhandler(sqlite3.Error)
    def unavailable(error):
        app.logger.error("Storage operation failed (%s)", type(error).__name__)
        return failure(ServiceUnavailable(description="Storage unavailable."))

    @app.errorhandler(HTTPException)
    def failure(error):
        response = error.get_response()
        if request.path.startswith("/d/"):
            response.set_data(render_template("error.html", message=error.description))
        else:
            response.set_data(app.json.dumps({"error": error.description}))
            response.mimetype = "application/json"
        return response

    return app


if __name__ == "__main__":
    logging.getLogger("werkzeug").disabled = True
    create_app().run(
        host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8080"))
    )
