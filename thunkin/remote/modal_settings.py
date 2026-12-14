"""Settings shared by the Modal deployment (`modal_app.py`) and the client (`modal_provider.py`).

No `modal` import here, so the client, the CLI and the tests can read them without the extra.

Facts below are from Modal's documentation as read on 2026-12-14 (DECISIONS D24 and the
WP-10 handoff list what was and was not confirmed). Prices change: re-check them before relying
on an estimate, and treat every cost this package computes as an estimate, not a bill.
"""

from __future__ import annotations

APP_NAME = "thunkin-remote"
SERVER_NAME = "ThunkinJobServer"

# D24: containers in the EEA (broad region, 1.15x price), requests routed through Dublin.
COMPUTE_REGION = "eu"
ROUTING_REGION = "eu-west"
REGION_MULTIPLIER = 1.15  # broad-region multiplier on Modal's base prices

GPU = "L4"  # cheapest GPU with enough memory for the trivial check; WP-11 picks its own
CPU_CORES = 2.0
MEMORY_MIB = 8192
PORT = 8000
MAX_CONTAINERS = 2  # a hard ceiling on parallel GPU containers (cost guard)
SCALEDOWN_WINDOW_S = 30  # idle seconds before a container stops (and stops costing)
STARTUP_TIMEOUT_S = 120
MAX_JOB_S = 1800  # the handler process exits if one job runs longer (Servers have no timeout)
MAX_BODY_BYTES = 256 * 1024 * 1024  # largest request the handler accepts (crops are small)

# Base prices in USD per second (Modal pricing page, 2026-12-14).
GPU_USD_PER_S = {
    "T4": 0.000150,
    "L4": 0.000206,
    "A10": 0.000275,
    "L40S": 0.000553,
    "A100": 0.000608,
    "A100-40GB": 0.000608,
    "A100-80GB": 0.000747,
    "H100": 0.001192,
    "H200": 0.001386,
    "B200": 0.002081,
}
CPU_USD_PER_CORE_S = 0.0000131
MEMORY_USD_PER_GIB_S = 0.00000222

# Planning assumption until measured live (see the handoff): seconds from the first request to a
# ready container with this image.
COLD_START_ESTIMATE_S = 60.0

# Packages in the container image (the handler needs only these; torch for GPU tasks).
IMAGE_PACKAGES = (
    "numpy>=1.26",
    "pillow>=10.0",
    "cryptography>=42",
    "torch>=2.4,<3",
)

# Environment variables the client reads (values never logged or stored by Thunkin).
ENV_PROXY_TOKEN_ID = "MODAL_PROXY_TOKEN_ID"
ENV_PROXY_TOKEN_SECRET = "MODAL_PROXY_TOKEN_SECRET"
ENV_URL = "THUNKIN_MODAL_URL"


def usd_per_s(gpu: str = GPU) -> float:
    """Price per second of one container of this deployment, region multiplier included."""
    base = (
        GPU_USD_PER_S[gpu]
        + CPU_USD_PER_CORE_S * CPU_CORES
        + MEMORY_USD_PER_GIB_S * MEMORY_MIB / 1024
    )
    return base * REGION_MULTIPLIER
