"""Tiny shared helper for `logs/<stage>.json`."""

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
