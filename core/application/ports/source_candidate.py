"""Temporary source outputs prepared for the existing publication journal."""

from pathlib import Path
from typing import Protocol


class SourceCandidate(Protocol):
    @property
    def root(self) -> Path: ...

    @property
    def extracted(self) -> Path: ...

    def save_index(self, index: dict) -> None: ...

    def save_wise_evidence(self, document: dict) -> None: ...

    def publication_bytes(self, *, scoped: bool) -> dict[str, bytes | None]: ...


class StageSourceCandidate(Protocol):
    def __call__(self, root: Path, month: str, work: Path, output: Path, *,
                 require_ledger: bool = True) -> SourceCandidate: ...
