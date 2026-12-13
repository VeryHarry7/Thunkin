"""The EVALUATION section 4 target table as data, loaded from `targets.yaml`."""

import operator
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from thunkin.errors import ContractError

TARGETS_PATH = Path(__file__).with_name("targets.yaml")
ALL_FIXTURES = tuple(f"F{i:02d}" for i in range(1, 11))
STAGES = ("shots", "segment", "plate", "scale", "composite", "track", "warp", "pipeline")
_COMPARATORS = {">=": operator.ge, "<=": operator.le, "==": None}
_EQ_TOL = 1e-12


@dataclass(frozen=True)
class Target:
    id: str
    stage: str
    metric: str
    fixtures: tuple[str, ...]
    comparator: str
    threshold: float
    where: dict[str, Any] = field(default_factory=dict)
    note: str = ""

    def check(self, value: float) -> bool:
        """True if `value` meets the target. `==` allows a 1e-12 float tolerance."""
        if self.comparator == "==":
            return abs(value - self.threshold) <= _EQ_TOL
        return bool(_COMPARATORS[self.comparator](value, self.threshold))

    def describe(self) -> str:
        return f"{self.comparator} {self.threshold:g}"

    def matches(self, params: dict[str, Any]) -> bool:
        """Whether a measurement with these parameters is covered by this target."""
        return all(params.get(k) in v for k, v in self.where.items())


def load_targets(path: str | Path = TARGETS_PATH) -> list[Target]:
    """Parse and validate the targets file."""
    doc = yaml.safe_load(Path(path).read_text("utf-8"))
    out: list[Target] = []
    for row in doc["targets"]:
        fx = row["fixtures"]
        fixtures = ALL_FIXTURES if fx == "all" else tuple(fx)
        t = Target(
            id=row["id"],
            stage=row["stage"],
            metric=row["metric"],
            fixtures=fixtures,
            comparator=row["comparator"],
            threshold=float(row["threshold"]),
            where={k: list(v) for k, v in (row.get("where") or {}).items()},
            note=row.get("note", ""),
        )
        if t.stage not in STAGES or t.comparator not in _COMPARATORS:
            raise ContractError(f"{path}: bad stage or comparator in target {t.id}")
        if any(f not in ALL_FIXTURES for f in t.fixtures):
            raise ContractError(f"{path}: unknown fixture id in target {t.id}")
        out.append(t)
    if len({t.id for t in out}) != len(out):
        raise ContractError(f"{path}: duplicate target ids")
    return out


@lru_cache(maxsize=1)
def default_targets() -> tuple[Target, ...]:
    return tuple(load_targets())
