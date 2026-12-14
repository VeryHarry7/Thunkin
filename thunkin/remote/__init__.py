"""Remote GPU execution layer. See README.md.

Stages build a `RemoteJob` and call `run_remote(job, provider, ...)`; they never call a provider
directly. Providers are registered here by name; `get_provider` constructs one.

This package's `__init__` stays light (no numpy, no project I/O) because the provider-side
handler imports `thunkin.remote.*` modules inside the GPU container.
"""

from __future__ import annotations

from typing import Any

from thunkin.errors import UserInputError

# name -> (module, class, one-line description); imported on use so optional extras stay optional
PROVIDERS: dict[str, tuple[str, str, str]] = {
    "fake": (
        "thunkin.remote.fake",
        "FakeProvider",
        "local subprocess, fake cost; CI and round-trip checks (no network, no GPU)",
    ),
    "modal": (
        "thunkin.remote.modal_provider",
        "ModalProvider",
        "Modal Server in the EU (compute region eu, routing eu-west); needs the remote-modal "
        "extra, a deployed server and a proxy token",
    ),
}


def get_provider(name: str, **kwargs: Any) -> Any:
    """Construct provider `name`. `BackendUnavailable` from its constructor propagates."""
    import importlib

    if name not in PROVIDERS:
        raise UserInputError(f"unknown remote provider '{name}'; available: {', '.join(PROVIDERS)}")
    module, cls, _ = PROVIDERS[name]
    return getattr(importlib.import_module(module), cls)(**kwargs)
