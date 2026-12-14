"""Pure root locations. Neither normalized claims nor query values grant writes."""
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RootLocation:
    path: Path
    identity: str

    def __post_init__(self):
        if not isinstance(self.path,Path):raise TypeError('Path value required')
        if type(self.identity) is not str or not self.identity:raise ValueError('explicit root identity required')
