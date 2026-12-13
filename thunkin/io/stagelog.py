"""Tiny shared helper for `logs/<stage>.json`."""

import json
import time
from pathlib import Path
from typing import Any

from thunkin.io.atomic import atomic_write_json


class StageLog:
    """Collects timings, parameters and warnings for one stage run, then writes the log."""

    def __init__(self, stage: str, backend: str, params: dict[str, Any] | None = None) -> None:
        self.stage = stage
        self.backend = backend
        self.params = dict(params or {})
        self.warnings: list[str] = []
        self.timings: dict[str, float] = {}
        self.extra: dict[str, Any] = {}
        self._t0 = time.perf_counter()

    def timer(self, name: str) -> "_Timer":
        return _Timer(self, name)

    def warn(self, message: str) -> None:
        self.warnings.append(message)

    def write(self, logs_dir: str | Path) -> Path:
        path = Path(logs_dir) / f"{self.stage}.json"
        self.timings["total_s"] = round(time.perf_counter() - self._t0, 4)
        atomic_write_json(
            path,
            {
                "stage": self.stage,
                "backend": self.backend,
                "params": self.params,
                "timings_s": self.timings,
                "warnings": self.warnings,
                **self.extra,
            },
        )
        return path


class _Timer:
    def __init__(self, log: StageLog, name: str) -> None:
        self._log, self._name = log, name

    def __enter__(self) -> None:
        self._t = time.perf_counter()

    def __exit__(self, *exc: object) -> None:
        self._log.timings[self._name] = round(time.perf_counter() - self._t, 4)


# ---- multi-entry logs (segment stage) -----------------------------------------------------
# A stage that runs per shot/character keeps one record per key under "entries", so re-running
# one shot does not erase another's numbers. The latest run's StageLog-style fields ("backend",
# "params", "timings_s" with "total_s", "warnings") are also written at the top level, so
# readers of the single-run format (eval `wall_time_s`) see the most recent run.


def read_stage_log(logs_dir: str | Path, stage: str) -> dict[str, Any]:
    path = Path(logs_dir) / f"{stage}.json"
    if not path.is_file():
        return {"stage": stage, "entries": {}}
    try:
        doc = json.loads(path.read_text("utf-8"))
    except json.JSONDecodeError:
        return {"stage": stage, "entries": {}}  # a log is not a contract; start afresh
    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), dict):
        return {"stage": stage, "entries": {}}
    return doc


def update_stage_log(
    logs_dir: str | Path,
    stage: str,
    key: str,
    record: dict[str, Any],
    *,
    latest: dict[str, Any] | None = None,
) -> Path:
    """Replace entry `key` in logs/<stage>.json (creating the file); `latest` (StageLog-style
    top-level fields for this run) replaces the previous top-level fields. Returns the path."""
    entries = read_stage_log(logs_dir, stage)["entries"]
    entries[key] = record
    doc = {"stage": stage, **(latest or {}), "latest_entry": key, "entries": entries}
    path = Path(logs_dir) / f"{stage}.json"
    atomic_write_json(path, doc)
    return path
