"""Deterministic, size-bounded zip archives (stdlib only) for payloads and results.

The same members always give the same bytes (sorted names, fixed timestamps and permissions,
no compression: members are PNGs or small JSON), so an archive's hash is a stable cache key.
Reading checks member names (no absolute paths, no `..`) and caps entry count and total size.
"""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any

FIXED_TIME = (1980, 1, 1, 0, 0, 0)
MAX_ENTRIES = 100_000
MAX_TOTAL_BYTES = 4 * 1024**3


class ArchiveError(ValueError):
    """The archive is malformed or unsafe."""


def _check_name(name: str) -> None:
    parts = name.split("/")
    if not name or name.startswith("/") or "\\" in name or any(p in ("", ".", "..") for p in parts):
        raise ArchiveError(f"unsafe archive member name {name!r}")


def write_archive(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as z:
        for name in sorted(members):
            _check_name(name)
            info = zipfile.ZipInfo(name, date_time=FIXED_TIME)
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3
            z.writestr(info, members[name])
    return buf.getvalue()


def read_archive(data: bytes) -> dict[str, bytes]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ArchiveError("not a zip archive") from exc
    with z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ArchiveError(f"archive has {len(infos)} members (limit {MAX_ENTRIES})")
        if sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
            raise ArchiveError("archive expands beyond the size limit")
        out: dict[str, bytes] = {}
        for info in infos:
            if info.is_dir():
                continue
            _check_name(info.filename)
            out[info.filename] = z.read(info)
        return out


def canonical_json(obj: Any) -> bytes:
    """UTF-8 JSON with sorted keys and no whitespace: the hashing and packing form."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
