"""Remote settings: defaults, an optional config file, environment overrides, then flags.

Config file: `$THUNKIN_CONFIG` if set, else `~/.config/thunkin/config.json`, section "remote":

    {"remote": {"provider": "modal", "max_usd": 2.0, "timeout_s": 1800, "poll_s": 1.0,
                "retries": 2, "providers": {"fake": {"delay_s": 0.1}}}}

Environment: `THUNKIN_REMOTE_PROVIDER`, `THUNKIN_MAX_USD`. Flags (`--remote-provider`,
`--max-usd`) win over both. No credentials here: providers read theirs from the environment.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from thunkin.errors import UserInputError

DEFAULT_MAX_USD = 2.0


def config_path() -> Path:
    env = os.environ.get("THUNKIN_CONFIG")
    return Path(env) if env else Path.home() / ".config" / "thunkin" / "config.json"


@dataclass
class RemoteConfig:
    provider: str | None = None
    max_usd: float = DEFAULT_MAX_USD
    timeout_s: float = 1800.0
    poll_s: float = 1.0
    retries: int = 2
    providers: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def load(cls, *, provider: str | None = None, max_usd: float | None = None) -> RemoteConfig:
        cfg = cls()
        path = config_path()
        if path.is_file():
            try:
                doc = json.loads(path.read_text("utf-8")).get("remote", {})
            except (OSError, json.JSONDecodeError, AttributeError) as exc:
                raise UserInputError(f"cannot read the config file {path}: {exc}") from None
            for k in ("provider", "max_usd", "timeout_s", "poll_s", "retries", "providers"):
                if k in doc:
                    setattr(cfg, k, doc[k])
        if os.environ.get("THUNKIN_REMOTE_PROVIDER"):
            cfg.provider = os.environ["THUNKIN_REMOTE_PROVIDER"]
        if os.environ.get("THUNKIN_MAX_USD"):
            try:
                cfg.max_usd = float(os.environ["THUNKIN_MAX_USD"])
            except ValueError:
                raise UserInputError("THUNKIN_MAX_USD must be a number") from None
        if provider:
            cfg.provider = provider
        if max_usd is not None:
            cfg.max_usd = float(max_usd)
        if cfg.max_usd < 0:
            raise UserInputError("--max-usd must be zero or more")
        return cfg

    def provider_kwargs(self, name: str) -> dict[str, Any]:
        return dict(self.providers.get(name, {}))
