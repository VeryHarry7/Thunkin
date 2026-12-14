"""`RemoteJob`: what to run remotely, and its content hash (cache and idempotency key).

A job is `{task, model_ref, inputs: {name: path | bytes | json}, params, seed}`. The content hash
is SHA-256 over a canonical description of the task (with its implementation version), the
model reference, every parameter, the seed and the SHA-256 of the bytes of every input, so any
change to any of them gives a new hash and nothing stale is ever returned from the cache.

The plaintext job envelope (what gets sealed and sent) is a deterministic archive:
`job.json` = {task, task_version, model_ref, params, seed, inputs: {name: "bytes"|"json"}}
plus `inputs/<name>` (raw bytes, or canonical JSON). The result envelope is `result.json` =
{ok, error, outputs: [names], meta} plus `outputs/<name>`.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from thunkin.errors import UserInputError
from thunkin.remote.archive import canonical_json, read_archive, write_archive

HASH_VERSION = "thunkin-remote-job/1"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


class EnvelopeError(ValueError):
    """A job or result envelope is malformed."""


@dataclass(frozen=True)
class RemoteJob:
    """One unit of remote work.

    inputs: name -> `Path` (file bytes are read), `bytes`, or any JSON value.
    units: work units (frames) for cost estimates only; not hashed, not sent.
    """

    task: str
    model_ref: str
    inputs: dict[str, Any] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    seed: int = 0
    units: int = 1

    def __post_init__(self) -> None:
        if not NAME_RE.match(self.task):
            raise UserInputError(f"remote task name {self.task!r} is not a valid name")
        for name in self.inputs:
            if not NAME_RE.match(name):
                raise UserInputError(f"remote input name {name!r} is not a valid name")
        if not isinstance(self.seed, int):
            raise UserInputError("seed must be an integer")
        try:
            canonical_json(self.params)
        except (TypeError, ValueError) as exc:
            raise UserInputError(f"job params must be JSON-serialisable: {exc}") from None

    # ---- inputs --------------------------------------------------------------------------------

    def input_bytes(self) -> dict[str, tuple[str, bytes]]:
        """name -> (kind, bytes) with kind "bytes" (file or raw bytes) or "json"."""
        out: dict[str, tuple[str, bytes]] = {}
        for name in sorted(self.inputs):
            v = self.inputs[name]
            if isinstance(v, Path):
                if not v.is_file():
                    raise UserInputError(f"remote job input {name!r}: {v} is not a file")
                out[name] = ("bytes", v.read_bytes())
            elif isinstance(v, bytes | bytearray):
                out[name] = ("bytes", bytes(v))
            else:
                out[name] = ("json", canonical_json(v))
        return out

    def task_version(self) -> str:
        from thunkin.remote.tasks import TASKS

        spec = TASKS.get(self.task)
        return spec.version if spec is not None else "unknown"

    def content_hash(self) -> str:
        """Hex SHA-256 over task (+version), model_ref, params, seed and every input's bytes."""
        desc = {
            "v": HASH_VERSION,
            "task": self.task,
            "task_version": self.task_version(),
            "model_ref": self.model_ref,
            "params": self.params,
            "seed": self.seed,
            "inputs": {
                name: {"kind": kind, "sha256": hashlib.sha256(data).hexdigest()}
                for name, (kind, data) in self.input_bytes().items()
            },
        }
        return hashlib.sha256(canonical_json(desc)).hexdigest()

    def payload_bytes(self) -> int:
        return sum(len(d) for _, d in self.input_bytes().values())

    # ---- spec files (CLI) ----------------------------------------------------------------------

    @classmethod
    def from_spec_file(cls, path: Path) -> RemoteJob:
        """Read a job spec: {"task", "model_ref", "inputs": {name: {"path": p} | {"json": v}},
        "params", "seed", "units"}. Relative paths are relative to the spec file."""
        try:
            doc = json.loads(Path(path).read_text("utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise UserInputError(f"cannot read job spec {path}: {exc}") from None
        if not isinstance(doc, dict) or "task" not in doc:
            raise UserInputError(f"{path}: a job spec needs at least a 'task'")
        inputs: dict[str, Any] = {}
        for name, v in (doc.get("inputs") or {}).items():
            if isinstance(v, dict) and set(v) == {"path"}:
                p = Path(v["path"])
                inputs[name] = p if p.is_absolute() else Path(path).parent / p
            elif isinstance(v, dict) and set(v) == {"json"}:
                inputs[name] = v["json"]
            else:
                raise UserInputError(
                    f"{path}: input {name!r} must be {{'path': ...}} or {{'json': ...}}"
                )
        return cls(
            task=doc["task"],
            model_ref=str(doc.get("model_ref", "none")),
            inputs=inputs,
            params=doc.get("params") or {},
            seed=int(doc.get("seed", 0)),
            units=int(doc.get("units", 1)),
        )


# ---- envelopes ---------------------------------------------------------------------------------


def pack_job(job: RemoteJob) -> bytes:
    data = job.input_bytes()
    head = {
        "task": job.task,
        "task_version": job.task_version(),
        "model_ref": job.model_ref,
        "params": job.params,
        "seed": job.seed,
        "inputs": {n: k for n, (k, _) in data.items()},
    }
    members = {"job.json": canonical_json(head)}
    members.update({f"inputs/{n}": d for n, (_, d) in data.items()})
    return write_archive(members)


@dataclass
class UnpackedJob:
    task: str
    task_version: str
    model_ref: str
    params: dict[str, Any]
    seed: int
    inputs: dict[str, Any]  # bytes for "bytes" inputs, decoded JSON for "json" inputs


def unpack_job(data: bytes) -> UnpackedJob:
    try:
        members = read_archive(data)
        head = json.loads(members["job.json"])
        inputs: dict[str, Any] = {}
        for name, kind in head["inputs"].items():
            raw = members[f"inputs/{name}"]
            inputs[name] = json.loads(raw) if kind == "json" else raw
        return UnpackedJob(
            task=head["task"],
            task_version=head["task_version"],
            model_ref=head["model_ref"],
            params=head["params"],
            seed=int(head["seed"]),
            inputs=inputs,
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise EnvelopeError(f"malformed job envelope ({type(exc).__name__})") from None


def pack_result(
    outputs: dict[str, bytes], *, ok: bool = True, error: str = "", meta: dict | None = None
) -> bytes:
    head = {"ok": ok, "error": error, "outputs": sorted(outputs), "meta": meta or {}}
    members = {"result.json": canonical_json(head)}
    members.update({f"outputs/{n}": d for n, d in outputs.items()})
    return write_archive(members)


@dataclass
class UnpackedResult:
    ok: bool
    error: str
    outputs: dict[str, bytes]
    meta: dict[str, Any]


def unpack_result(data: bytes) -> UnpackedResult:
    try:
        members = read_archive(data)
        head = json.loads(members["result.json"])
        outputs = {n: members[f"outputs/{n}"] for n in head["outputs"]}
        for n in outputs:
            if not NAME_RE.match(n):
                raise ValueError("bad output name")
        return UnpackedResult(bool(head["ok"]), str(head["error"]), outputs, dict(head["meta"]))
    except (KeyError, ValueError, TypeError) as exc:
        raise EnvelopeError(f"malformed result envelope ({type(exc).__name__})") from None
