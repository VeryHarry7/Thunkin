"""track stage. See README.md."""

from functools import partial

from thunkin import registry

BACKENDS = registry.backends("track")
get = partial(registry.get, "track")
