"""Upload policy shared by browser and API clients."""

import threading
import time
from pathlib import Path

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


class UploadLimit:
    def __init__(self):
        self.lock = threading.Lock()
        self.windows = {}

    def allow(self, address):
        with self.lock:
            now = time.monotonic()
            self.windows = {k: v for k, v in self.windows.items() if v[0] > now}
            if address not in self.windows and len(self.windows) >= 4096:
                return False
            end, count = self.windows.get(address, (now + 60, 0))
            if count >= 10:
                return False
            self.windows[address] = (end, count + 1)
            return True
