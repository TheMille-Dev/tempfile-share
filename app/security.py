"""Upload policy shared by browser and API clients."""

import math
import re
import threading
import time
from collections import OrderedDict
from ipaddress import IPv6Address
from pathlib import Path
from urllib.parse import urlsplit

from werkzeug.utils import secure_filename

BLOCKED = {
    "exe",
    "dll",
    "so",
    "dylib",
    "bat",
    "cmd",
    "ps1",
    "sh",
    "scr",
    "com",
    "pif",
    "application",
    "gadget",
    "msi",
    "msp",
    "hta",
    "cpl",
    "msc",
    "jar",
    "py",
    "pyc",
    "rb",
    "pl",
    "php",
    "asp",
    "aspx",
    "jsp",
    "war",
    "ear",
    "class",
    "vbs",
    "wsf",
    "jnlp",
    "app",
    "appx",
    "msix",
    "apk",
    "ipa",
    "xpi",
    "crx",
    "deb",
    "rpm",
    "snap",
    "flatpak",
    "appimage",
    "js",
    "vbe",
    "lnk",
    "reg",
}


def safe_name(filename, data):
    name = secure_filename(filename)
    if (
        not name
        or len(name) > 200
        or any(s.lower()[1:] in BLOCKED for s in Path(name).suffixes)
    ):
        return None
    if data.startswith((b"MZ", b"\x7fELF", b"#!")):
        return None
    return name


def normalize_origin(value):
    """Return one canonical HTTP(S) origin for links and browser POST checks."""
    message = "BASE_URL must be an HTTP(S) origin, e.g. https://share.example.org."
    if (
        not isinstance(value, str)
        or not value.isascii()
        or not value.isprintable()
        or any(c in value for c in " ?#\\%")
    ):
        raise ValueError(message)
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ValueError(message) from None
    host = url.hostname
    if (
        url.scheme not in ("http", "https")
        or not host
        or url.username is not None
        or url.path not in ("", "/")
        or url.netloc.endswith(":")
        or port == 0
    ):
        raise ValueError(message)
    if ":" in host:
        host = f"[{IPv6Address(host)}]"
    elif len(host) > 253 or not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in host.split(".")
    ):
        raise ValueError(message)
    default_port = 443 if url.scheme == "https" else 80
    suffix = f":{port}" if port and port != default_port else ""
    return f"{url.scheme}://{host}{suffix}"


class UploadLimit:
    """Fixed windows, ordered by expiry so each entry is evicted just once."""

    def __init__(self):
        self.lock = threading.Lock()
        self.windows = OrderedDict()

    def retry_after(self, address):
        with self.lock:
            now = time.monotonic()
            while self.windows:
                oldest_end, _ = next(iter(self.windows.values()))
                if oldest_end > now:
                    break
                self.windows.popitem(last=False)
            if address not in self.windows and len(self.windows) >= 4096:
                return math.ceil(oldest_end - now)
            end, count = self.windows.get(address, (now + 60, 0))
            if count >= 10:
                return math.ceil(end - now)
            self.windows[address] = (end, count + 1)
            return 0
