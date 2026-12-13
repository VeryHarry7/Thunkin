"""segment stage. See README.md."""

from functools import partial

from thunkin import registry

BACKENDS = registry.backends("segment")
get = partial(registry.get, "segment")
