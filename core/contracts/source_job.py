"""Versioned messages for one importer child; payloads stay off the task log."""
from dataclasses import dataclass, field

VERSION = 1
PORTABLE_DEMO_ROOT_ENV = "LEDGER_PACKAGE_DEMO_ROOT"


@dataclass
class SourceReports:
    versions: dict | None = None
    alipayhk: dict | None = None
    enrichment: dict | None = None
    native: dict | None = None
    wise: dict | None = None
    window: list = field(default_factory=list)

    def __post_init__(self):
        for report in (self.versions, self.alipayhk, self.enrichment, self.native, self.wise):
            if report is not None and not isinstance(report, dict):
                raise ValueError("invalid source diagnostics")
        if not isinstance(self.window, list) or not all(isinstance(row, dict) for row in self.window):
            raise ValueError("invalid month-window diagnostics")

    def capture(self, name):
        """Supply a destination for one provider or recognition hook."""
        return lambda payload: setattr(self, name, payload)


@dataclass(frozen=True)
class SourceJobResult:
    code: int
    value: dict
    reports: SourceReports = field(default_factory=SourceReports)
