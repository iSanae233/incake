"""External constructor compatibility only; internal code uses pure context/assembly."""
from dataclasses import dataclass,fields
from core.contracts.execution_context import LedgerContext as _Context
from core.application.execution_context import current,using
from core.composition.execution_context import workspace_context


@dataclass(frozen=True)
class LedgerContext(_Context):
    """Keep the original class address, same-class dataclass and pickle behavior."""
    def __post_init__(self):
        value = workspace_context(self.root, self.code_root, self.month, self.stage, self.run_id, self.origin)
        for field in fields(value):object.__setattr__(self,field.name,getattr(value,field.name))
