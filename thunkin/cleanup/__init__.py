"""cleanup stage. See README.md."""

from functools import partial

from thunkin import registry

BACKENDS = registry.backends("cleanup")
get = partial(registry.get, "cleanup")
