"""Modal deployment of the remote handler: a GPU **Server** pinned to the EU (DECISIONS D24).

Deploy (needs the remote-modal extra and a Modal account token; see thunkin/remote/README.md):

    pip install -e ".[remote-modal]"
    modal deploy -m thunkin.remote.modal_app

The Server runs `python -m thunkin.remote.server` in the container. It is not a Function and has
no `@modal.method`: Modal proxies request and response bodies straight to the container and does
not store them (Functions would keep inputs and outputs for up to 7 days). Containers are
scheduled in compute region `eu`, requests routed through `eu-west`; proxy-token authentication
stays on (Servers require it by default). One job per container, at most `MAX_CONTAINERS`
containers, scale to zero after `SCALEDOWN_WINDOW_S` idle seconds.

This module imports `modal` at the top on purpose: it is only for `modal deploy`, never imported
by Thunkin itself or by CI.
"""

from __future__ import annotations

import subprocess
import sys

import modal

from thunkin.remote import modal_settings as S

image = (
    modal.Image.debian_slim(python_version="3.11")
    .uv_pip_install(*S.IMAGE_PACKAGES)
    .env({"PYTHONUNBUFFERED": "1", "THUNKIN_MAX_JOB_S": str(S.MAX_JOB_S)})
    .add_local_python_source("thunkin")
)

app = modal.App(S.APP_NAME)


@app.server(
    name=S.SERVER_NAME,
    image=image,
    gpu=S.GPU,
    cpu=S.CPU_CORES,
    memory=S.MEMORY_MIB,
    compute_region=S.COMPUTE_REGION,
    routing_region=S.ROUTING_REGION,
    port=S.PORT,
    unauthenticated=False,
    target_concurrency=1,
    max_concurrency=1,
    max_containers=S.MAX_CONTAINERS,
    scaledown_window=S.SCALEDOWN_WINDOW_S,
    startup_timeout=S.STARTUP_TIMEOUT_S,
)
class ThunkinJobServer:
    @modal.enter()
    def start(self) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "thunkin.remote.server", "--port", str(S.PORT)]
        )

    @modal.exit()
    def stop(self) -> None:
        self.proc.terminate()
