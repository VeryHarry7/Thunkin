"""Error types shared by every stage."""


class ThunkinError(Exception):
    """Base class for all Thunkin errors."""


class ContractError(ThunkinError):
    """An on-disk or in-memory contract (schema, directory rule, shape) was violated."""


class BackendUnavailable(ThunkinError):  # noqa: N818
    """A backend cannot run here (missing GPU, weights or tool). Never fall back silently."""


class UserInputError(ThunkinError):
    """The user supplied something unusable (bad path, bad argument)."""
