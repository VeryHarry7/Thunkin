"""shots stage. See README.md."""

from functools import partial

from thunkin import registry

BACKENDS = registry.backends("shots")
get = partial(registry.get, "shots")

from thunkin.shots import histogram, pyscenedetect  # noqa: E402,F401  (registers backends)
