"""plate stage. See README.md."""

from functools import partial

from thunkin import registry

BACKENDS = registry.backends("plate")
get = partial(registry.get, "plate")
