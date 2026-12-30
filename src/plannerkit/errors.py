"""Public validation errors with machine-readable codes."""
from collections.abc import Sequence


class PlanError(ValueError):
    """A rejected operation. The code and path include no submitted values."""

    def __init__(self, code: str, path: Sequence[str | int] = ()) -> None:
        self.code = code
        self.path = tuple(path)
        super().__init__(code)

    def as_dict(self) -> dict:
        return {"code": self.code, "path": list(self.path)}
