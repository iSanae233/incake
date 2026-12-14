"""Fresh issuance evidence and narrow month file observations."""
from datetime import date
from pathlib import Path
import re

from core.contracts import request_memo
from core.adapters.archive_records import latest_archive
from core.adapters.read_storage import FileReadStorage, file_ref
from core.contracts.errors import PeriodError
from core.contracts.period import calendar_at
from core.contracts.month_files import LEDGER_DIGEST, included_month
from core.contracts.storage_values import ReadChangedError, ReadKey, ReadProof, observed_dependencies


_storage = FileReadStorage()
MONTH = re.compile(r'(?!0000)[0-9]{4}-(?:0[1-9]|1[0-2])\Z')
WORKBOOK_PREFIXES = ("序时账", "资产负债表", "利润表", "现金流量表", "台账与附注")
from core.contracts.month_files import POLICY_DIGEST, PRICES_DIGEST, MAIN_DIGEST
CLOSE_SENTINELS = (POLICY_DIGEST, PRICES_DIGEST, MAIN_DIGEST, LEDGER_DIGEST)


def _revision(path):
    return _storage.probe(file_ref(path)).revision



def _exists(path):return _revision(path).kind!='missing'



def _is_file(path):return _revision(path).kind=='file'



def _is_dir(path):return _revision(path).kind=='directory'



def _read_text(path):
    try:return _storage.read_blob(file_ref(path)).data.decode('utf-8').replace('\r\n','\n').replace('\r','\n')
    except OSError as exc:
        if exc.filename is not None:exc.filename=str(Path(path))
        raise



def _children(path):
    try:
        value=_storage.list_dir(file_ref(path))
        if value.revision.kind=='missing':raise FileNotFoundError(2,'No such file or directory',str(path))
        return tuple(Path(path)/member.name for member in value.members)
    except OSError as exc:
        if exc.filename is not None:exc.filename=str(Path(path))
        raise



def _physical_root(root):
    ref=file_ref(root);_storage.probe(ref)
    return Path(ref.physical_path)



def _collect(operation,factory,observations=()):
    # Only new factories validate. A hit in the request memo remains the same
    # read snapshot, including its old evidence for any parent to inspect.
    with request_memo.capture() as observed:value=factory()
    proof=ReadProof(ReadKey(operation),observed_dependencies((*observations,*observed)),
                    'month-files.observed.v1',False)
    if not _storage.valid(proof):raise ReadChangedError('Month inputs changed during collection')
    from core.contracts.request_memo import observe
    observe(proof)
    return value



def _validated_read(function):
    from functools import wraps
    @wraps(function)
    def read(*args,**kwargs):
        return _collect('month-files.'+function.__name__,lambda:function(*args,**kwargs))
    return read



def calendar_period(month, as_of=None):
    return calendar_at(month, date.today() if as_of is None else as_of)


def _month_file(root, month):
    return root / "ledger" / month[:4] / f"{month[5:7]}.bean"



@_validated_read
def _reports_ready(root, month):
    ""





















    d = root / "reports" / month
    if not _is_dir(d):
        return False
    if any(_is_file(d / name) for name in CLOSE_SENTINELS):
        return True
    names = [f.name for f in _children(d) if f.suffix == ".xlsx"]
    return all(any(n.startswith(p) for n in names) for p in WORKBOOK_PREFIXES)



@_validated_read
def _in_main(root, month):
    main = root / "main.bean"
    if not _exists(main):
        return False
    return any(included_month(line) == month for line in _read_text(main).splitlines())



def _issued(month_exists, included, reports_ready, latest_archive):
    """The single issuance predicate, usable with fresh or owned evidence."""
    return bool((month_exists and included and reports_ready) or latest_archive)



def legacy_issue_evidence(root, month):
    """Read the workbook markers and original include used by pre-archive books."""
    root = Path(root)
    reports = _reports_ready(root, month)
    linked = reports and _exists(_month_file(root, month)) and _in_main(root, month)
    return reports, bool(linked)


@request_memo.fresh()
@_validated_read
def has_issued(root, month):
    """Fresh evidence of any issued history, including known early issues.

    This does not mean formally closed: calendar completion and formal archive
    selection are separate. Writers use this uncached history predicate to
    protect every issued period, without loading queue/state/workflow.
    """
    root = Path(root)
    exists = _exists(_month_file(root, month))
    included = exists and _in_main(root, month)
    reports = included and _reports_ready(root, month)
    latest = latest_archive(root, month) if not reports else None
    return _issued(exists, included, reports, latest)

