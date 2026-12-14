"""Dependency-checked ledger queries and bounded in-memory projections."""
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, field
from decimal import getcontext
from pathlib import Path
import threading

from core.application.query_scope import ReadScopes
from core.application.ports.ledger_reader import NativeLedgerReader
from core.application.ports.report_files import ReportFiles
from core.application.ports.month_read_files import MonthReadFiles
from core.application.ports.read_storage import ReadStorage
from core.application.ports.root_binding import RootBinding
from core.application.ports.source_reads import SourceReads
from core.contracts import request_memo
from core.contracts.errors import CorrectionError
from core.contracts.storage_values import PhysicalRoot, ReadChangedError, ReadKey, ReadProof, observed_dependencies
from core.domain.report_totals import BalancesAt, RatesAt


@dataclass
class Ledger:
    """一次加载的结果。entries 视为**只读**——它被多个请求共享。"""
    root: Path
    entries: list
    options: dict
    balance_errors: int
    balance_error_details: tuple = ()
    _proof: object = None
    _gaps: tuple = ()
    _runtime: tuple = ()
    _filename: str = ""


@dataclass
class _Entry:
    root_key: str
    scope: tuple
    ledger: object=None
    derived: OrderedDict=field(default_factory=OrderedDict)


@dataclass
class _Derived:
    value: object
    proof: object



def _changed(message='读取期间账本已变化，请重新读取。'):
    return CorrectionError(message,code='ledger_signature_changed',status=409)

def _decimal_key():
    ctx=getcontext()
    return (ctx.prec,ctx.rounding,ctx.Emin,ctx.Emax,ctx.capitals,ctx.clamp,
            tuple(sorted((key.__name__,value) for key,value in ctx.traps.items())))

class LedgerQueries:
    """Use verified accounting inputs and publication scope for every read."""

    MAX_ROOTS = 8
    MAX_DERIVED = 128

    def __init__(self, *, roots: RootBinding, reader: ReadStorage, native: NativeLedgerReader,
                 publication, signature, observe_main, digest_inputs, content_digest, report_files: ReportFiles, saved_voucher_proof, month_reads: MonthReadFiles, correction_facts, refund_files, source_reads: SourceReads):
        self._roots = roots
        self.scopes = ReadScopes(roots)
        self._reader = reader
        self._native = native
        self._reading = publication.reading
        self.reading = publication.reading
        self.require_visible = publication.require_visible
        self.publication_epoch = publication.epoch
        self.pending_apply_months = publication.pending_apply_months
        self.observes_apply_status = publication.observes_apply_status
        self.publication_write_issue = publication.write_issue
        self.signature = signature
        self.report_files = report_files
        self.entry_files = report_files.entry_files
        self.saved_voucher_proof = saved_voucher_proof
        self.month_reads = month_reads
        self.correction_facts = correction_facts
        self.refund_files = refund_files
        self.source_reads = source_reads
        self._observe_main = observe_main
        self._digest_inputs = digest_inputs
        self._content_digest = content_digest
        self._lock = threading.RLock()
        self._cache = OrderedDict()
        self._counters = {'load':0, 'hit':0, 'miss':0}


    def _root(self, root):return self._roots.fresh_root(root).identity


    def _proof(self, root,operation,observations,complete=False):
        deps=observed_dependencies(observations)
        return ReadProof(ReadKey(operation,PhysicalRoot(self._root(root)),()),deps,'ledger-cache.'+operation+'.v1',complete)


    def _observe(self, proof):
        for item in proof.dependencies:request_memo.observe(item)
        request_memo.observe(proof)


    def _parse(self, root):
        """Native accounting runs once; diagnostic balance/hard policy is unchanged."""
        value=self._native.read(root)
        bal=[error for error in value.errors if 'Balance' in type(error).__name__]
        hard=[error for error in value.errors if 'Balance' not in type(error).__name__]
        assert not hard,hard[:3]
        return Ledger(Path(root),value.entries,value.options,len(bal),tuple(bal),
                      value.proof,value.gaps,value.runtime,value.filename)


    def _entry(self, root, generation):
        key = self._root(root)
        scope = (self._native.filename(root), _decimal_key(), generation)
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None and hit.scope == scope:
                self._cache.move_to_end(key)
                self._counters['hit'] += 1
                return hit
            self._counters['miss'] += 1
            entry = _Entry(key, scope)
            self._cache[key] = entry
            self._cache.move_to_end(key)
            while len(self._cache) > self.MAX_ROOTS:
                self._cache.popitem(last=False)
        return entry


    def _discard(self, entry):
        with self._lock:
            if self._cache.get(entry.root_key) is entry:
                self._cache.pop(entry.root_key, None)


    def _same_binding(self, root, entry, *, check_context=True):
        return (self._root(root) == entry.root_key and self._native.filename(root) == entry.scope[0]
                and (not check_context or _decimal_key() == entry.scope[1]))


    def _same(self, root, entry, proof, *, check_context=True):
        return self._same_binding(root, entry, check_context=check_context) and self._reader.valid(proof)


    def load(self, root):
        with self._reading(root) as generation:
            try:
                entry=self._entry(root, generation)
                with self._lock:cached=entry.ledger
                if cached is not None:
                    if cached._runtime == self._native.runtime_token() and self._reader.valid(cached._proof):
                        # A stable hit skips the parser. If files change during the
                        # hit check, report the conflict before handing out entries.
                        if not self._same(root, entry, cached._proof):
                            raise _changed()
                        self._observe(cached._proof)
                        return cached
                    # No factory has run yet. A changed include becomes a fresh miss,
                    # never a second accounting execution after a failed native load.
                    self._discard(entry)
                    entry=self._entry(root, generation)
                with self._lock:self._counters['load']+=1
                value=self._parse(root)
                own=value._proof
                complete=own.coverage_complete
                combined=self._proof(root,'verified-native',(own,),complete)
                value._proof=combined
                if not self._same(root, entry, combined, check_context=complete):raise _changed()
                if complete:
                    with self._lock:
                        if self._cache.get(entry.root_key) is entry:entry.ledger=value
                self._observe(combined);return value
            except ReadChangedError as exc:raise _changed() from exc


    def month_digest(self, root, month):
        """Memoize the digest only after its native inputs and policy reads were observed."""
        with self._reading(root) as generation:
            root = self._roots.fresh_root(root).path

            def calculate():
                cutoff, version, basis = self._digest_inputs(root, month)
                return self._content_digest(self.load(root).entries, root, cutoff, version, basis)

            return self._derive(root, ('month-ledger-digest', 2, month), calculate, generation, month_digest=True)


    @staticmethod
    def is_persistent_projection(factory):
        return type(factory) in (RatesAt, BalancesAt)


    def derive(self, root, key, factory):
        """Run an arbitrary factory once; only owned named projections can persist."""
        with self._reading(root) as generation:
            if self.is_persistent_projection(factory):
                return self._derive(root, key, factory, generation)
            return self._uncached(root, factory)


    def _uncached(self, root, factory):
        """Retain the public legacy fence for callers with undeclared file reads."""
        binding = self._root(root)
        previous = self.signature(root)
        try:
            with request_memo.capture() as observed:
                # The public ledger factory entrypoint remains bound to main.bean.
                self._observe_main(root)
                value = factory()
            proof = self._proof(root, 'derived', observed)
            if self._root(root) != binding or not self._reader.valid(proof) or self.signature(root) != previous:
                raise _changed('计算期间账本已变化，请重新读取。')
            self._observe(proof)
            return value
        except ReadChangedError as exc:
            raise _changed() from exc


    def _derive(self, root, key, factory, generation, *, month_digest=False):
        try:
            entry = self._entry(root, generation)
            with self._lock:
                ledger = entry.ledger
            if month_digest:
                cache_key = ('month-digest', key)
            elif ledger is not None and factory.entries is ledger.entries:
                if ledger._runtime != self._native.runtime_token() or not self._reader.valid(ledger._proof):
                    self._discard(entry)
                    raise _changed('计算所用的账本已变化，请重新读取。')
                cache_key = (type(factory), factory.cutoff, factory.currencies, getattr(factory, "base", None))
            else:
                # A projection of caller-owned entries has no persisted authority.
                return self._uncached(root, factory)
            with self._lock:
                cached = entry.derived.get(cache_key)
            if cached is not None and self._same(root, entry, cached.proof):
                with self._lock:
                    if cache_key in entry.derived:
                        entry.derived.move_to_end(cache_key)
                self._observe(cached.proof)
                return deepcopy(cached.value)
            with request_memo.capture() as observed:
                value = factory()
            native = tuple(item for item in observed
                           if isinstance(item, ReadProof) and item.key.operation == 'verified-native')
            complete = ((bool(native) if month_digest else True)
                        and all(p.coverage_complete for p in observed if isinstance(p, ReadProof)))
            dependencies = observed if month_digest else (ledger._proof, *observed)
            proof = self._proof(root, 'derived', dependencies, complete)
            if not self._same(root, entry, proof, check_context=complete):
                raise _changed('计算期间账本已变化，请重新读取。')
            if complete:
                owned = deepcopy(value)
                with self._lock:
                    if self._cache.get(entry.root_key) is entry:
                        entry.derived[cache_key] = _Derived(owned, proof)
                        entry.derived.move_to_end(cache_key)
                        while len(entry.derived) > self.MAX_DERIVED:
                            entry.derived.popitem(last=False)
            self._observe(proof)
            return value
        except ReadChangedError as exc:
            raise _changed() from exc


    def declared_inputs(self, root):
        """Return the verified syntax-only native declaration proof."""
        return self._native.declared_inputs(root)


    def observe_query(self, root, operation, calculate):
        """Run one read under a pinned root and validate the facts it used."""
        with request_memo.scope(), request_memo.capture() as observed:
            physical = self._roots.read_root(root).path
            value = calculate(physical)
        proof = self.validate_observations(operation, observed)
        if self._roots.fresh_root(root).path != physical:
            raise ReadChangedError('Requested workspace binding changed')
        return physical, value, proof

    def validate_observations(self, operation, observations):
        proof = ReadProof(ReadKey(operation), observed_dependencies(observations),
                          'read-context.observed.v1', False)
        if not self._reader.valid(proof):
            raise ReadChangedError('Observed read inputs changed')
        request_memo.observe(proof)
        return proof


    def observe_entries(self, root, entries):
        """Export existing proof whenever a caller supplies our exact native entries."""
        key = self._root(root)
        with self._lock:
            entry = self._cache.get(key)
            ledger = entry.ledger if entry is not None else None
        if ledger is not None and entries is ledger.entries:
            self._observe(ledger._proof)


    def invalidate(self, root=None):
        key=self._root(root) if root is not None else None
        with self._lock:
            if root is None:self._cache.clear()
            else:self._cache.pop(key,None)


    def stats(self):
        with self._lock:return dict(self._counters,roots=len(self._cache),derived=sum(len(e.derived) for e in self._cache.values()))
