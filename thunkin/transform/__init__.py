"""transform stage. See README.md."""

from functools import partial

from thunkin import registry

BACKENDS = registry.backends("transform")
get = partial(registry.get, "transform")
