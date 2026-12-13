"""Backend registry: `register(stage, name)` decorator and `get(stage, name, **kwargs)`."""

from collections.abc import Callable
from typing import Any

from thunkin.errors import UserInputError

STAGES = ("shots", "segment", "plate", "track", "transform", "cleanup")

_BACKENDS: dict[str, dict[str, type]] = {s: {} for s in STAGES}


def backends(stage: str) -> dict[str, type]:
    """The live name -> class mapping for a stage (the stage package's `BACKENDS`)."""
    if stage not in _BACKENDS:
        raise UserInputError(f"unknown stage '{stage}'; known: {', '.join(STAGES)}")
    return _BACKENDS[stage]


def register(stage: str, name: str) -> Callable[[type], type]:
    """Class decorator registering a backend under `stage`/`name`."""

    def deco(cls: type) -> type:
        table = backends(stage)
        if name in table:
            raise ValueError(f"backend '{name}' already registered for stage '{stage}'")
        table[name] = cls
        return cls

    return deco


def get(stage: str, name: str, **kwargs: Any) -> Any:
    """Construct a backend. `BackendUnavailable` raised by its constructor propagates unchanged."""
    table = backends(stage)
    if name not in table:
        known = ", ".join(sorted(table)) or "(none registered)"
        raise UserInputError(f"unknown {stage} backend '{name}'; available: {known}")
    return table[name](**kwargs)
