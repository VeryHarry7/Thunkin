"""Result cache: `$THUNKIN_CACHE/remote/<hash>/{outputs/, job.json}`.

A job whose content hash has an entry here is never resubmitted. Entries are written to a
temporary sibling and renamed into place, so a crash never leaves a half entry. `job.json` holds
only non-content facts: provider, timings, sizes, cost, task name, model reference, the names
(not values) of params and inputs. Never params values (they may hold a prompt), never keys.

In-flight jobs are recorded in `$THUNKIN_CACHE/remote/inflight/<hash>.json` (provider, request
id, state, times) while `run_remote` waits, so `thunkin remote status <hash>` can report them.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from thunkin.errors import UserInputError
from thunkin.io.atomic import atomic_write_json

HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def cache_root() -> Path:
    return Path(os.environ.get("THUNKIN_CACHE", Path.home() / ".cache" / "thunkin")) / "remote"


@dataclass
class CacheEntry:
    hash: str
    path: Path
    meta: dict[str, Any]

    @property
    def outputs_dir(self) -> Path:
        return self.path / "outputs"

    def output(self, name: str) -> Path:
        return self.outputs_dir / name


class ResultCache:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else cache_root()

    def _check(self, h: str) -> None:
        if not HASH_RE.match(h):
            raise UserInputError(f"not a job hash: {h!r} (64 hex characters expected)")

    def path(self, h: str) -> Path:
        self._check(h)
        return self.root / h

    def get(self, h: str) -> CacheEntry | None:
        p = self.path(h)
        meta_path = p / "job.json"
        if not meta_path.is_file() or not (p / "outputs").is_dir():
            return None
        try:
            meta = json.loads(meta_path.read_text("utf-8"))
        except json.JSONDecodeError:
            return None
        return CacheEntry(h, p, meta)

    def staging_dir(self, h: str) -> Path:
        """A fresh temp directory on the cache's filesystem for building entry `h`."""
        self._check(h)
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / f".{h}.tmp-{os.getpid()}-{time.monotonic_ns()}"
        tmp.mkdir()
        return tmp

    def commit(self, h: str, staging: Path, meta: dict[str, Any]) -> CacheEntry:
        """Write job.json into `staging` and atomically move it to the entry path."""
        atomic_write_json(staging / "job.json", meta)
        final = self.path(h)
        if final.exists():  # a concurrent run finished first; keep theirs
            shutil.rmtree(staging, ignore_errors=True)
        else:
            os.replace(staging, final)
        entry = self.get(h)
        assert entry is not None
        return entry

    def entries(self) -> list[CacheEntry]:
        if not self.root.is_dir():
            return []
        out = []
        for p in sorted(self.root.iterdir()):
            if HASH_RE.match(p.name):
                e = self.get(p.name)
                if e is not None:
                    out.append(e)
        return out

    def size_bytes(self, entry: CacheEntry) -> int:
        return sum(f.stat().st_size for f in entry.path.rglob("*") if f.is_file())

    def clear(self, h: str | None = None) -> int:
        """Remove one entry, or every entry and stale temp directory. Returns entries removed."""
        if h is not None:
            p = self.path(h)
            if p.exists():
                shutil.rmtree(p)
                return 1
            return 0
        n = 0
        if self.root.is_dir():
            for p in self.root.iterdir():
                if HASH_RE.match(p.name) or p.name.startswith("."):
                    shutil.rmtree(p, ignore_errors=True)
                    n += 1 if HASH_RE.match(p.name) else 0
        return n

    # ---- in-flight records -----------------------------------------------------------------

    def inflight_path(self, h: str) -> Path:
        self._check(h)
        return self.root / "inflight" / f"{h}.json"

    def set_inflight(self, h: str, record: dict[str, Any]) -> None:
        atomic_write_json(self.inflight_path(h), record)

    def get_inflight(self, h: str) -> dict[str, Any] | None:
        p = self.inflight_path(h)
        if not p.is_file():
            return None
        try:
            return json.loads(p.read_text("utf-8"))
        except json.JSONDecodeError:
            return None

    def clear_inflight(self, h: str) -> None:
        self.inflight_path(h).unlink(missing_ok=True)
