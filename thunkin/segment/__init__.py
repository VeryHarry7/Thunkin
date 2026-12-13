"""segment stage. See README.md."""

from functools import partial

from thunkin import registry
from thunkin.segment import colorkey as _colorkey  # noqa: F401  (registers "colorkey")
from thunkin.segment import sam2 as _sam2  # noqa: F401  (registers "sam2"; torch loads lazily)

BACKENDS = registry.backends("segment")
get = partial(registry.get, "segment")
