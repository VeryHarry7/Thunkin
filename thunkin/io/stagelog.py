"""`logs/<stage>.json` (docs/ARCHITECTURE.md section 8): timings, backend, parameters, warnings.

The file holds one entry per unit of work (e.g. "s001/c1"), so re-running one shot does not
erase another's numbers: {"stage": ..., "entries": {key: record}}. Records are free-form dicts.
"""

import json
from pathlib import Path
from typing import Any

from thunkin.io.atomic import atomic_write_json


def stage_log_path(logs_dir: str | Path, stage: str) -> Path:
    return Path(logs_dir) / f"{stage}.json"


def read_stage_log(logs_dir: str | Path, stage: str) -> dict[str, Any]:
    path = stage_log_path(logs_dir, stage)
    if not path.is_file():
        return {"stage": stage, "entries": {}}
    try:
        doc = json.loads(path.read_text("utf-8"))
    except json.JSONDecodeError:
        return {"stage": stage, "entries": {}}  # a log is not a contract; start afresh
    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), dict):
        return {"stage": stage, "entries": {}}
    return doc


def update_stage_log(logs_dir: str | Path, stage: str, key: str, record: dict[str, Any]) -> Path:
    """Replace entry `key` in logs/<stage>.json (creating the file) and return its path."""
    doc = read_stage_log(logs_dir, stage)
    doc["stage"] = stage
    doc["entries"][key] = record
    path = stage_log_path(logs_dir, stage)
    atomic_write_json(path, doc)
    return path
