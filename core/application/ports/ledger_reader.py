"""Verified accounting input for ledger queries and downstream read proofs."""
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from core.contracts.storage_values import ReadProof


@dataclass(frozen=True)
class NativeRead:
    entries: list
    errors: list
    options: dict
    proof: ReadProof
    gaps: tuple[str, ...]
    filename: str
    runtime: tuple


class NativeLedgerReader(Protocol):
    def filename(self, root: Path) -> str: ...
    def runtime_token(self) -> tuple: ...
    def read(self, root: Path) -> NativeRead: ...
    def declared_inputs(self, root: Path) -> ReadProof | None: ...
