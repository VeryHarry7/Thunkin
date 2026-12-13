"""`logs/stage_state.json`: which stages ran, with what inputs, and what each run did.

Every stage entry holds a `token`: a hash of everything the stage's result depends on (its own
parameters plus the tokens of the stages it reads). `thunkin run` skips a stage when its stored
token equals the freshly computed one and its output files are complete. The `history` list
records, per `thunkin run`, which stages were executed and which skipped; tests and `thunkin
status` read it instead of guessing from timings.
"""

import hashlib
import json
import time
from typing import Any

from thunkin.io.atomic import atomic_write_json
from thunkin.io.project import Project

STATE_FILE = "stage_state.json"
HISTORY_LIMIT = 50


def token(*parts: Any) -> str:
    """Stable hash of JSON-serialisable parts."""
    blob = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


class StageState:
    def __init__(self, project: Project) -> None:
        self.path = project.logs_dir / STATE_FILE
        self.doc: dict[str, Any] = {"schema_version": 1, "stages": {}, "history": []}
        if self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text("utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("stages"), dict):
                    self.doc.update(loaded)
            except json.JSONDecodeError:
                pass  # not a contract: a damaged state file just means "re-run everything"
        self._run: dict[str, Any] | None = None

    @property
    def stages(self) -> dict[str, dict[str, Any]]:
        return self.doc["stages"]

    def get(self, key: str) -> dict[str, Any] | None:
        return self.stages.get(key)

    def is_current(self, key: str, tok: str) -> bool:
        entry = self.get(key)
        return entry is not None and entry.get("token") == tok

    def record(self, key: str, tok: str, seconds: float, warnings: list[str], **extra: Any) -> None:
        prev = self.get(key) or {}
        self.stages[key] = {
            "token": tok,
            "seconds": round(seconds, 3),
            "runs": int(prev.get("runs", 0)) + 1,
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "warnings": warnings,
            **extra,
        }

    def begin_run(self, command: dict[str, Any]) -> None:
        self._run = {
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "command": command,
            "executed": [],
            "skipped": [],
        }
        self.doc["history"].append(self._run)
        del self.doc["history"][:-HISTORY_LIMIT]

    def note(self, key: str, executed: bool) -> None:
        assert self._run is not None
        self._run["executed" if executed else "skipped"].append(key)

    def save(self) -> None:
        atomic_write_json(self.path, self.doc)

    def last_run(self) -> dict[str, Any]:
        return self.doc["history"][-1]


def read_state(project: Project) -> StageState:
    return StageState(project)
