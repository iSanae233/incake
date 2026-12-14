"""Explicit root observations, separate request snapshots and fresh bindings."""
from os import PathLike
from typing import Protocol
from core.contracts.root_values import RootLocation


class RootBinding(Protocol):
    def read_root(self,requested: str | PathLike[str]) -> RootLocation: ...
    def fresh_root(self,requested: str | PathLike[str]) -> RootLocation: ...
