"""Fresh persisted correction-ticket adapter; no lifecycle/application imports."""
from contextlib import contextmanager
from pathlib import Path
import json
import os
import re
import time
from core.contracts.admission import _issued_scope
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest
from core.adapters import run_records
from core.adapters.root_binding import FileRootBinding
from core.contracts.operation_paths import CORRECTION_ACTIVE


class _Pending(Exception):pass


def _scope(root):return os.path.normcase(str(Path(root).resolve()))

def _read(path):
    try:
        value=json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}


class CorrectionTicket:
    """Narrow verified candidate-scope provider; never a general service bundle."""
    def __init__(self,origin,cid,kind,identity,run_id,nonce,*,candidate_child=False,root_binding=None):
        self.roots = FileRootBinding() if root_binding is None else root_binding
        self.origin = self.roots.fresh_root(origin).path;self.cid=cid;self.kind=kind;self.identity=identity
        self.run_id=run_id;self.nonce=nonce;self.child=candidate_child
        self.caller_pid=os.getpid();self.caller_birth=run_records.process_birth(self.caller_pid)
        self.revision=None
        if (not re.fullmatch(r'cor-[0-9a-f]{32}',str(cid)) or kind not in ('preview','execute','recover')
                or not re.fullmatch(r'(?:pv|ce)-[0-9a-f]{32}',str(identity))
                or not isinstance(run_id,str) or not re.fullmatch(r'(?!0000)[0-9]{4}-(?:0[1-9]|1[0-2])-correction_'+kind+r'-[0-9]+',run_id)
                or not isinstance(nonce,str) or not nonce):self._fail()
        if identity.split('-',1)[0]!=('pv' if kind=='preview' else 'ce'):self._fail()
        if candidate_child and kind!='preview':self._fail()

    def _fail(self,detail='当前更正票据无法核实，未授权写入。',*,lost=False):
        raise CorrectionError(detail,code='execution_ticket_lost' if lost else 'invalid_execution_ticket',status=409)

    def _check(self,operation='issued-write',*,pending=False):
        if operation!='issued-write' or os.getpid()!=self.caller_pid:self._fail(lost=True)
        current_birth=run_records.process_birth(self.caller_pid)
        if self.caller_birth is not None and current_birth!=self.caller_birth:self._fail(lost=True)
        lease=_read(self.origin/CORRECTION_ACTIVE)
        if (lease.get('kind'),lease.get('correction_id'),lease.get('identity'))!=(self.kind,self.cid,self.identity):self._fail(lost=not pending)
        if lease.get('admission_phase')!='ready' or not lease.get('run_id') or not lease.get('worker_pid'):
            if pending:raise _Pending()
            self._fail('更正启动登记尚未完成，不能写入。',lost=True)
        if lease['run_id']!=self.run_id:self._fail(lost=not pending)
        lock=run_records.read_lock(self.origin) or {};meta=run_records.read_meta(self.origin,self.run_id) or {}
        if not isinstance(meta, dict) or not meta.get('worker_ready'):
            if pending:raise _Pending()
            self._fail(lost=True)
        if (lock.get('nonce')!=self.nonce or lock.get('root_scope')!=self.roots.fresh_root(self.origin).identity
                or lock.get('run_id')!=self.run_id or lock.get('stage')!='correction_'+self.kind
                or not lock.get('pid') or lock['pid']!=lease.get('owner_pid') or not run_records.pid_alive(lock['pid'])):self._fail(lost=not pending)
        parent_birth=run_records.process_birth(lock['pid'])
        if lease.get('owner_started') is not None and parent_birth!=lease['owner_started']:self._fail(lost=not pending)
        if (meta.get('run_id')!=self.run_id or meta.get('stage')!='correction_'+self.kind
                or not meta.get('running') or meta.get('cancelled')
                or list(meta.get('cmd') or ())[-3:]!=[self.kind,self.cid,self.identity]
                or meta.get('pid')!=lease['worker_pid']):self._fail(lost=not pending)
        worker=lease['worker_pid'];expected_birth=lease.get('worker_started');actual_birth=run_records.process_birth(worker)
        if not run_records.pid_alive(worker) or expected_birth is not None and actual_birth!=expected_birth:self._fail(lost=not pending)
        if meta.get('worker_started')!=expected_birth:self._fail(lost=not pending)
        if self.child:
            if os.getppid()!=worker:self._fail(lost=not pending)
        elif worker!=self.caller_pid:self._fail(lost=not pending)
        draft=_read(self.origin/'corrections/drafts'/(self.cid+'.json'))
        if (draft.get('id')!=self.cid or draft.get('_root')!=correction_digest(self.roots.fresh_root(self.origin).identity)
                or draft.get('state')=='cancelled' or draft.get('revision')!=lease.get('draft_revision')):self._fail(lost=not pending)
        expected=draft.get('_preview_identity') if self.kind=='preview' else (draft.get('_execution') or {}).get('execution_id')
        if expected!=self.identity:self._fail(lost=not pending)
        if self.revision is None:self.revision=lease['draft_revision']
        elif lease['draft_revision']!=self.revision:self._fail(lost=True)
        return None

    def wait_ready(self,timeout=5):
        """Read-only bounded startup wait; caller must not hold the parent root lock."""
        end=time.monotonic()+timeout
        while True:
            try:self._check(pending=True);return self
            except _Pending:
                if time.monotonic()>=end:self._fail('更正启动登记未完成，未授权写入。')
                time.sleep(.01)

    def check_origin(self,origin,cid,preview_id):
        if self.roots.fresh_root(origin).identity!=self.roots.fresh_root(self.origin).identity or cid!=self.cid or preview_id!=self.identity or self.kind!='preview':self._fail()
        self._check()

    def verify(self, root, cid, kind, identity):
        """Confirm the same live ticket immediately before the owned write."""
        if (self.roots.fresh_root(root).identity != self.roots.fresh_root(self.origin).identity
                or (cid, kind, identity) != (self.cid, self.kind, self.identity)):
            self._fail(lost=True)
        self._check()

    def _candidate(self,root):
        if self.kind!='preview':self._fail()
        expected=self.origin/'corrections/previews'/self.identity/'candidate'
        # Resolve only after rejecting the whole controlled tail's link aliases.
        cursor=self.origin
        for part in ('corrections','previews',self.identity,'candidate'):
            cursor=cursor/part
            if cursor.is_symlink() or hasattr(cursor,'is_junction') and cursor.is_junction():self._fail()
        if self.roots.fresh_root(root).path!=expected or not expected.is_dir():self._fail()
        return self.roots.fresh_root(expected).identity

    @contextmanager
    def scope(self,candidate):
        physical=self._candidate(candidate);self._check()
        def fresh(operation):
            if self._candidate(candidate)!=physical:self._fail(lost=True)
            return self._check(operation)
        with _issued_scope(physical,'correction-candidate',('issued-write',),fresh,
                target_identity_of=lambda requested: self.roots.fresh_root(requested).identity) as permit:
            yield permit
