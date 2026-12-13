"""track stage. See README.md."""

from functools import partial

from thunkin import registry

BACKENDS = registry.backends("track")
get = partial(registry.get, "track")

from thunkin.track import articulated, lucas_kanade  # noqa: E402,F401  (registers backends)
