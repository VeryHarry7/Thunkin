"""plate stage. See README.md."""

from functools import partial

from thunkin import registry

BACKENDS = registry.backends("plate")
get = partial(registry.get, "plate")

from thunkin.plate import backends  # noqa: E402,F401  (registers backends)
