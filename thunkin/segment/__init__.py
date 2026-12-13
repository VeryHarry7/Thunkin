"""segment stage. See README.md."""

from functools import partial

from thunkin import registry
from thunkin.segment import colorkey as _colorkey  # noqa: F401  (registers "colorkey")

BACKENDS = registry.backends("segment")
get = partial(registry.get, "segment")
