"""JSON schema validation for contract files."""

import json
from functools import cache
from importlib import resources
from typing import Any

from jsonschema import Draft202012Validator

from thunkin.errors import ContractError

SCHEMA_NAMES = ("manifest", "shot", "prompts", "control_points", "edit")


@cache
def _validator(name: str) -> Draft202012Validator:
    if name not in SCHEMA_NAMES:
        raise ContractError(f"unknown schema '{name}'; known: {', '.join(SCHEMA_NAMES)}")
    text = resources.files("thunkin.schemas").joinpath(f"{name}.json").read_text("utf-8")
    schema = json.loads(text)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate(name: str, obj: Any, *, where: str = "<memory>") -> None:
    """Validate `obj` against schema `name`; raise ContractError naming `where` on failure."""
    errors = sorted(_validator(name).iter_errors(obj), key=lambda e: list(e.absolute_path))
    if errors:
        e = errors[0]
        path = "/".join(str(p) for p in e.absolute_path) or "<root>"
        raise ContractError(f"{where}: invalid {name} at {path}: {e.message}")
