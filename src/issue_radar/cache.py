"""A tiny on-disk cache so a second run costs zero requests.

Unauthenticated GitHub allows only 60 REST calls and 10 searches per hour, which
is not enough to explore anything. Caching is therefore a feature, not an
optimisation: without it the tool is unusable for its own use case.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

CACHE_VERSION = 1
DEFAULT_TTL = 6 * 3600


def default_cache_path() -> Path:
    override = os.environ.get("ISSUE_RADAR_CACHE")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return Path(base) / "issue-radar" / "cache.json"
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return Path(base) / "issue-radar" / "cache.json"


class Cache:
    """JSON-file cache with per-entry TTL and ETag support."""

    def __init__(self, path: Path | None = None, ttl: int = DEFAULT_TTL) -> None:
        self.path = Path(path) if path is not None else default_cache_path()
        self.ttl = ttl
        self._data: dict[str, dict] | None = None

    # -- persistence -----------------------------------------------------
    def _load(self) -> dict[str, dict]:
        if self._data is not None:
            return self._data
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            raw = {}
        if not isinstance(raw, dict) or raw.get("version") != CACHE_VERSION:
            raw = {}
        entries = raw.get("entries")
        self._data = entries if isinstance(entries, dict) else {}
        return self._data

    def save(self) -> None:
        if self._data is None:
            return
        payload = {"version": CACHE_VERSION, "entries": self._data}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            os.replace(tmp, self.path)  # atomic on Windows and POSIX
        except OSError:
            pass  # a read-only or full disk must never break a query

    # -- entry access ----------------------------------------------------
    def get(self, key: str, *, ignore_ttl: bool = False) -> dict | None:
        entry = self._load().get(key)
        if not isinstance(entry, dict):
            return None
        if not ignore_ttl and time.time() - float(entry.get("ts", 0)) > self.ttl:
            return None
        return entry

    def put(self, key: str, data: object, etag: str | None = None) -> None:
        self._load()[key] = {"ts": time.time(), "etag": etag, "data": data}

    def clear(self) -> int:
        entries = self._load()
        count = len(entries)
        entries.clear()
        self.save()
        return count

    def __len__(self) -> int:
        return len(self._load())


class NullCache(Cache):
    """No-op cache for ``--no-cache``: never touches the disk."""

    def __init__(self) -> None:
        super().__init__(path=Path(os.devnull))
        self._data = {}

    def save(self) -> None:  # noqa: D102 - intentionally nothing
        return

    def put(self, key: str, data: object, etag: str | None = None) -> None:
        self._load()[key] = {"ts": time.time(), "etag": etag, "data": data}
