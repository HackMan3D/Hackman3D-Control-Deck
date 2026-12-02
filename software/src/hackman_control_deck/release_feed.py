from __future__ import annotations

import json
import re
import platform
import ssl
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

import certifi
from PySide6.QtCore import QByteArray, QObject, QThread, Signal

from .constants import APP_VERSION, RELEASE_MANIFEST_URL

_VERSION_PART = re.compile(r"\d+")


@dataclass(frozen=True)
class ReleaseFeedData:
    latest_version: str
    download_url: str
    roadmap_progress: float
    release_notes: str = ""
    usage_endpoint: str = ""
    supporter_endpoint: str = ""
    download_sha256: str = ""

    @property
    def update_available(self) -> bool:
        return version_key(self.latest_version) > version_key(APP_VERSION)


def version_key(version: str) -> tuple[int, ...]:
    parts = tuple(int(part) for part in _VERSION_PART.findall(version))
    return parts or (0,)


def parse_release_feed(payload: bytes | bytearray | QByteArray) -> ReleaseFeedData:
    document = json.loads(bytes(payload).decode("utf-8"))
    if not isinstance(document, dict) or document.get("schema") != 1:
        raise ValueError("Unsupported release feed")

    latest_version = str(document.get("latest_version", "")).strip()
    if not latest_version or not _VERSION_PART.search(latest_version):
        raise ValueError("Missing latest version")

    downloads = document.get("downloads", {})
    if not isinstance(downloads, dict):
        downloads = {}
    platform_key = {
        "darwin": "macos",
        "win32": "windows",
    }.get(sys.platform, "linux")
    if platform_key == "linux":
        machine = platform.machine().casefold()
        architecture = "aarch64" if machine in {"aarch64", "arm64"} else "x86_64"
        platform_key = f"linux_{architecture}"
    installers = document.get("installers", {})
    if not isinstance(installers, dict):
        installers = {}
    download = installers.get(
        platform_key,
        downloads.get(platform_key, downloads.get("linux", downloads.get("website", ""))),
    )
    if isinstance(download, dict):
        download_url = str(download.get("url", "")).strip()
        download_sha256 = str(download.get("sha256", "")).strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", download_sha256):
            download_sha256 = ""
    else:
        download_url = str(download).strip()
        download_sha256 = ""

    roadmap = document.get("roadmap", {})
    if not isinstance(roadmap, dict):
        roadmap = {}

    def percentage(value: object) -> float:
        try:
            normalized = round(float(value), 1)
        except (TypeError, ValueError):
            normalized = 0.0
        return max(0.0, min(100.0, normalized))

    progress_value = roadmap.get("progress", roadmap.get("pro", 0))
    anonymous_usage = document.get("anonymous_usage", {})
    if not isinstance(anonymous_usage, dict):
        anonymous_usage = {}
    usage_endpoint = str(anonymous_usage.get("endpoint", "")).strip()
    if not usage_endpoint.startswith("https://"):
        usage_endpoint = ""
    supporter = document.get("supporter", {})
    if not isinstance(supporter, dict):
        supporter = {}
    supporter_endpoint = str(supporter.get("endpoint", "")).strip().rstrip("/")
    if not supporter_endpoint.startswith("https://"):
        supporter_endpoint = ""
    return ReleaseFeedData(
        latest_version=latest_version,
        download_url=download_url,
        roadmap_progress=percentage(progress_value),
        release_notes=str(document.get("release_notes", "")).strip(),
        usage_endpoint=usage_endpoint,
        supporter_endpoint=supporter_endpoint,
        download_sha256=download_sha256,
    )


class ReleaseFeedClient(QObject):
    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._worker: _ReleaseFeedWorker | None = None

    @property
    def is_busy(self) -> bool:
        return self._worker is not None

    def check(self) -> None:
        if self._worker is not None or not RELEASE_MANIFEST_URL:
            return
        worker = _ReleaseFeedWorker(RELEASE_MANIFEST_URL, self)
        worker.received.connect(self._received)
        worker.request_failed.connect(self.failed)
        worker.finished.connect(self._worker_finished)
        self._worker = worker
        worker.start()

    def _received(self, payload: bytes) -> None:
        try:
            self.loaded.emit(parse_release_feed(payload))
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            self.failed.emit(str(error))

    def _worker_finished(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()


class _ReleaseFeedWorker(QThread):
    received = Signal(bytes)
    request_failed = Signal(str)

    def __init__(self, url: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._url = url

    def run(self) -> None:
        separator = "&" if "?" in self._url else "?"
        # Frozen macOS and Windows builds do not always inherit a usable
        # system CA path. Certifi is bundled with the application so the
        # release feed keeps normal HTTPS certificate verification.
        context = ssl.create_default_context(cafile=certifi.where())
        last_error: OSError | urllib.error.URLError | None = None
        for attempt in range(2):
            request_url = f"{self._url}{separator}t={int(time.time() * 1000) + attempt}"
            request = urllib.request.Request(
                request_url,
                headers={
                    "User-Agent": "HackMan3D-Control-Deck",
                    "Cache-Control": "no-cache",
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=8, context=context) as response:
                    self.received.emit(response.read(256 * 1024))
                return
            except (OSError, urllib.error.URLError) as error:
                last_error = error
                if attempt == 0:
                    self.msleep(350)
        self.request_failed.emit(str(last_error or "Update service unavailable"))
