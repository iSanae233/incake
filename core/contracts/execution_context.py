"""Pure execution locations and metadata; no filesystem or write authority."""
from dataclasses import dataclass,replace
from pathlib import Path


class ContextRequired(ValueError):
    """An execution boundary omitted an explicit data or code location."""


@dataclass(frozen=True)
class LedgerContext:
    root: Path
    code_root: Path
    month: str | None = None
    stage: str | None = None
    run_id: str | None = None
    origin: Path | None = None

    def __post_init__(self):
        object.__setattr__(self,'root',Path(self.root))
        object.__setattr__(self,'code_root',Path(self.code_root))
        if self.origin is not None:object.__setattr__(self,'origin',Path(self.origin))

    def for_root(self,root):
        return replace(self,root=root)

    def for_operation(self,month,stage):
        return replace(self,month=month,stage=stage)
