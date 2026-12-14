"""Pure planning for explicitly proven native event identities.

Importers must supply the identity contract. A generic serial, merchant order,
amount or narration is never promoted to a native identity by this module.
No input is rewritten here; conflicting events yield no safe publication plan.
"""
from dataclasses import dataclass
from datetime import date,datetime
from decimal import Decimal
from typing import Mapping
import hashlib
import json


from core.contracts.identity import NativeIdentity


@dataclass(frozen=True)
class Record:
    identity: NativeIdentity | None
    facts: Mapping


@dataclass(frozen=True)
class Duplicate:
    identity: NativeIdentity
    indices: tuple[int,...]


@dataclass(frozen=True)
class Conflict:
    identity: NativeIdentity
    indices: tuple[int,...]
    fingerprints: tuple[str,...]


class NativeIdentityConflict(ValueError):
    def __init__(self,conflicts):
        super().__init__('同一原始流水出现不一致的内容，本次识别未发布；请核对来源后重新识别。')
        self.conflicts=tuple(conflicts)


@dataclass(frozen=True)
class Plan:
    _indices: tuple[int,...]
    duplicates: tuple[Duplicate,...]
    conflicts: tuple[Conflict,...]

    @property
    def safe_indices(self):
        if self.conflicts:raise NativeIdentityConflict(self.conflicts)
        return self._indices


def _canonical(value):
    if value is None or isinstance(value,(str,bool,int)):return value
    if isinstance(value,Decimal):
        if not value.is_finite():raise ValueError('Native facts require finite Decimal amounts')
        # Use the exact coefficient/exponent, independent of Decimal context.
        text=format(value,'f')
        if '.' in text:text=text.rstrip('0').rstrip('.')
        return {'decimal':text if value else '0'}
    if isinstance(value,(datetime,date)):return {'date':value.isoformat()}
    if isinstance(value,Mapping):
        if any(not isinstance(k,str) for k in value):raise ValueError('Native fact keys must be strings')
        return {'mapping':[[k,_canonical(v)] for k,v in sorted(value.items())]}
    if isinstance(value,(tuple,list)):return {'sequence':[_canonical(v) for v in value]}
    raise ValueError('Native facts require explicit JSON values, dates or Decimal; floats are not supported')


def facts_fingerprint(facts):
    if not isinstance(facts,Mapping):raise ValueError('Native facts must be a mapping')
    body=json.dumps(_canonical(facts),ensure_ascii=False,sort_keys=True,separators=(',',':'))
    return hashlib.sha256(body.encode('utf-8')).hexdigest()


def plan(records):
    records=tuple(records);groups={};kept=set(range(len(records)))
    for index,record in enumerate(records):
        if record.identity is None:continue
        if not isinstance(record.identity,NativeIdentity):raise ValueError('Unproven native identity')
        groups.setdefault(record.identity,[]).append((index,facts_fingerprint(record.facts)))
    duplicates=[];conflicts=[]
    for identity,rows in groups.items():
        if len(rows)<2:continue
        indices=tuple(i for i,_ in rows);fingerprints=tuple(f for _,f in rows)
        if len(set(fingerprints))!=1:
            conflicts.append(Conflict(identity,indices,fingerprints))
        else:
            duplicates.append(Duplicate(identity,indices));kept.difference_update(indices[1:])
    return Plan(tuple(sorted(kept)),tuple(duplicates),tuple(conflicts))


def deduplicate(entries,identity_of,facts_of):
    """Return retained entries plus provenance; raise before returning a partial batch."""
    entries=tuple(entries)
    prepared=[Record(identity_of(entry),facts_of(entry)) for entry in entries]
    result=plan(prepared)
    return [entries[i] for i in result.safe_indices],result
