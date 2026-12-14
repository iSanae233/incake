"""Immutable read facts only. No root discovery, clock, I/O or write capability."""
from dataclasses import dataclass
from datetime import date
import re

from core.contracts.period import MONTH


@dataclass(frozen=True)
class IdentityReadMapping:
    candidate:str
    original:str
    def __post_init__(self):
        if not all(isinstance(v,str) and v for v in (self.candidate,self.original)):raise ValueError('read mapping requires normalized identities')


@dataclass(frozen=True)
class QueryScope:
    root_identity:str
    as_of:date|None=None
    month:str|None=None
    stage:str|None=None
    archive:str|None=None
    identity_mapping:IdentityReadMapping|None=None
    def __post_init__(self):
        if not isinstance(self.root_identity,str) or not self.root_identity:raise ValueError('normalized read root required')
        if self.as_of is not None and not isinstance(self.as_of,date):raise ValueError('explicit date required')
        for value in (self.month,self.stage,self.archive):
            if value is not None and not isinstance(value,str):raise ValueError('read selections must be string or null')
        if self.identity_mapping is not None and not isinstance(self.identity_mapping,IdentityReadMapping):raise ValueError('read mapping must be an immutable value')


@dataclass(frozen=True)
class IssuedVoucherScope:
    """Original locator identity used only when rendering an issued journal."""

    root_key: str
    month: str
    archive: str

    def __post_init__(self):
        if not isinstance(self.root_key, str) or not re.fullmatch(r"[0-9a-f]{64}", self.root_key):
            raise ValueError("invalid issued voucher root key")
        if not isinstance(self.month, str) or not MONTH.fullmatch(self.month):
            raise ValueError("invalid issue month")
        if not isinstance(self.archive, str) or not re.fullmatch(r"v[0-9]+", self.archive):
            raise ValueError("invalid issue version")
