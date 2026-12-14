"""transform stage. See README.md."""

from functools import partial

from thunkin import registry

BACKENDS = registry.backends("transform")
get = partial(registry.get, "transform")

from thunkin.remote import transform as _remote  # noqa: E402,F401  (registers remote_identity)
from thunkin.transform import scale  # noqa: E402,F401  (registers backends)
