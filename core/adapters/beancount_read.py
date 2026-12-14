"""Read the local journal once and prove the complete observed input set."""
from dataclasses import replace
from collections import OrderedDict
from threading import RLock
from decimal import localcontext
from io import BytesIO, TextIOWrapper
import os
from pathlib import Path
from core.journal import loader, booking
from core.journal.core import data
from core.journal.parser import parser
from core.journal.utils import encryption
from core.adapters.read_storage import FileReadStorage,file_ref,logical_path
from core.application.ports.ledger_reader import NativeRead
from core.contracts import request_memo
from core.contracts.operation_paths import UPLOAD_MANIFEST
from core.contracts.source_formats import CREDENTIAL_EXT
from core.contracts.storage_values import PhysicalRoot,ReadChangedError,ReadKey,ReadProof,observed_dependencies


class ArchiveInputError(ValueError):
    """An include cannot be replayed from an independent copy of the ledger."""


def portable_input(root, path):
    try:
        resolved = Path(path).resolve()
        protected = (root / 'config' / 'secrets').resolve()
    except (OSError, RuntimeError):
        raise ArchiveInputError('归档输入位置无法核实。') from None
    if not resolved.is_relative_to(root) or resolved.is_relative_to(protected):
        raise ArchiveInputError('归档包含账本范围以外或受保护的输入。')
    relative = resolved.relative_to(root)
    suffix = resolved.suffix.lower()
    if (suffix in CREDENTIAL_EXT - {'.yaml', '.yml'}
            or (relative.parts and relative.parts[0] == 'imports' and suffix in CREDENTIAL_EXT
                and resolved.name != UPLOAD_MANIFEST)):
        raise ArchiveInputError('归档不能读取来源凭据。')
    return resolved


def _archive_encrypted(filename, data):
    if Path(filename).suffix != '.asc':
        return False
    try:
        with TextIOWrapper(BytesIO(data), encoding='ascii') as source:
            return '--BEGIN PGP MESSAGE--' in source.read(1024)
    except UnicodeDecodeError:
        return False


class BeancountReadAdapter:
    def __init__(self,storage=None):
        self.storage=storage if storage is not None else FileReadStorage()
        self._syntax=OrderedDict();self._syntax_lock=RLock()

    def runtime_token(self):
        if loader.ENGINE_ABI != 'incake-journal-1':
            raise RuntimeError("Journal runtime contract changed; review storage and cache compatibility")
        return (loader.ENGINE_ABI, id(loader._load), id(loader._read_sources),
                id(loader._transform), id(loader._uncached_load_file), id(parser.parse_string),
                id(booking.book), id(booking.pad), id(booking.validate))

    def filename(self,root):
        # Preserve the original logical spelling for journal metadata.
        return os.path.normpath(logical_path(Path(root)/'main.bean',expand_user_env=True))

    def _syntax_for(self,blob,filename):
        # Cache only immutable include/plugin/document declarations from this
        # exact grammar input/report filename. Never entries, booking or flags.
        # The grammar requires a literal keyword for each declaration
        # that could extend the read set. Ordinary posting-only files still go
        # through the complete native accounting parser and all its checks.
        lowered = blob.data.lower()
        if b"\x00" not in lowered and not any(word in lowered for word in (b"include", b"plugin", b"document", b"option")):
            return (), (), False, ()
        key=(filename,blob.revision.content_revision,id(parser.parse_string))
        with self._syntax_lock:
            if key in self._syntax:
                self._syntax.move_to_end(key);return self._syntax[key]
        entries,errors,options=parser.parse_string(blob.data,report_filename=filename,dedent=False)
        result=(tuple(options.get('include',())),tuple(str(name) for name,_ in options.get('plugin',())),
                bool(options.get('documents')),tuple(entry.filename for entry in entries if isinstance(entry,data.Document)))
        with self._syntax_lock:
            self._syntax[key]=result;self._syntax.move_to_end(key)
            while len(self._syntax)>128:self._syntax.popitem(last=False)
        return result

    def _preflight(self,root,filename,*,archive=False):
        gaps=[];seen=set();sources=[filename]
        physical=Path(root).resolve()
        with request_memo.capture() as observations,localcontext():
            # Expansion/home and symlink origin of the top-level request is a
            # dependency, separately from the once-bound physical bytes.
            self.storage.probe(file_ref(Path(root)/'main.bean',root=root,expand_user_env=True))
            while sources:
                filename=os.path.normpath(sources.pop(0))
                if filename in seen:continue
                checked = portable_input(physical, filename) if archive else None
                ref=file_ref(filename,root=root)
                if archive and Path(ref.physical_path) != checked:
                    raise ReadChangedError('归档输入位置在核实期间变化。')
                if not Path(ref.physical_path).is_relative_to(physical):gaps.append('external-include')
                probe=self.storage.probe(ref)
                if probe.revision.kind=='missing':continue
                if archive and Path(filename).suffix == '.gpg':
                    raise ArchiveInputError('加密账簿的嵌套输入未能独立冻结')
                if not archive and encryption.is_encrypted_file(filename):
                    # Never decrypt in preflight or execute transformations here.
                    self.storage.read_blob(ref);gaps.append('encrypted-input');continue
                seen.add(filename)
                blob=self.storage.read_blob(ref)
                if archive and _archive_encrypted(filename, blob.data):
                    raise ArchiveInputError('加密账簿的嵌套输入未能独立冻结')
                includes,plugins,document_dirs,documents=self._syntax_for(blob,filename)
                if plugins:gaps.extend('unreviewed-plugin:'+name for name in plugins)
                if document_dirs:gaps.append('document-directory-discovery')
                for document in documents:self.storage.probe(file_ref(document,root=root))
                directory=os.path.dirname(filename)
                for pattern in includes:
                    if archive:
                        if os.path.isabs(pattern):
                            raise ArchiveInputError('归档需要相对账本路径的 include')
                        portable_input(physical, Path(directory) / pattern)
                    matches=self.storage.expand_glob(file_ref(directory,root=root),pattern,style='python-glob')
                    sources.extend(os.path.normpath(match.path) for match in matches.matches)
        return tuple(observations),seen,tuple(dict.fromkeys(gaps))

    def archive_inputs(self, root):
        """Enumerate relocatable include paths from syntax without executing plugins."""
        root = Path(root).resolve()
        observations, files, gaps = self._preflight(root, str(root / 'main.bean'), archive=True)
        proof = ReadProof(ReadKey('archive-includes'), observed_dependencies(observations),
                          'beancount.include-paths.v1', False)
        if not self.storage.valid(proof):
            raise ReadChangedError('账簿的 include 在收集归档输入期间变化')
        return tuple(sorted(Path(f).relative_to(root).as_posix() for f in files)), bool(gaps)

    def declared_inputs(self, root):
        """Fresh syntax-derived inputs for a review, without invoking any plugin."""
        filename = self.filename(root)
        try:
            observations, files, gaps = self._preflight(root, filename)
        except ReadChangedError:
            raise
        except (OSError, ValueError, RuntimeError, ArithmeticError):
            return None
        if not files or gaps:
            return None
        with request_memo.capture() as review_roles:
            # These inputs determine account labels, source selection and the
            # decision catalogue even when main.bean does not include them.
            for name in ('accounts.bean', 'config/setup.yaml', 'config/policy.yaml'):
                ref = file_ref(Path(root) / name, root=root)
                if self.storage.probe(ref).revision.kind == 'file':
                    self.storage.read_blob(ref)
        proof = ReadProof(ReadKey('beancount-declared-inputs'),
                          observed_dependencies((*observations, *review_roles)),
                          'incake.journal.v1.declared-inputs.v1', False)
        if not self.storage.valid(proof):
            raise ReadChangedError('Observed ledger declarations changed during review')
        return proof

    def _read_once(self,root):
        runtime=self.runtime_token();filename=self.filename(root);dependencies=();seen=set();gaps=()
        try:dependencies,seen,gaps=self._preflight(root,filename)
        except ReadChangedError:raise
        except (OSError,ValueError,RuntimeError,ArithmeticError) as exc:
            # Preserve native behavior on inputs whose preflight cannot be
            # established. It still runs once; uncertainty never admits cache.
            gaps=('preflight-incomplete:'+type(exc).__name__,)
        if encryption.is_encrypted_file(filename):
            gaps=(*gaps,'encrypted-input')
        entries,errors,options=loader._uncached_load_file(filename)
        if self.runtime_token()!=runtime:raise ReadChangedError('Journal provider changed during loading')
        if set(options.get('include',()))!=seen:gaps=(*gaps,'native-include-closure-differs')
        proof=ReadProof(ReadKey('beancount-native',PhysicalRoot(os.path.normcase(str(Path(root).resolve()))),(filename,)),
                        observed_dependencies(dependencies),'incake.journal.v1.native-inputs.v1',not gaps)
        # Native load is the only accounting operation. Never reconstruct its
        # entries, normalize its metadata or clear its Decimal flags.
        return NativeRead(entries,errors,options,proof,tuple(dict.fromkeys(gaps)),filename,runtime)


    def read(self,root):
        # Capture the entire native call, including known reads made by a
        # plugin. Gaps control persistence, never whether known facts matter.
        with request_memo.capture() as observed:result=self._read_once(root)
        deps=observed_dependencies((result.proof,*observed))
        child_partial=any(isinstance(item,ReadProof) and not item.coverage_complete for item in observed)
        proof=replace(result.proof,dependencies=deps,
                      coverage_complete=result.proof.coverage_complete and not child_partial)
        if deps and not self.storage.valid(proof):raise ReadChangedError('Observed ledger inputs changed during native loading')
        gaps=(*result.gaps,'partial-child-proof') if child_partial else result.gaps
        return replace(result,proof=proof,gaps=tuple(dict.fromkeys(gaps)))


_measurement_reader=BeancountReadAdapter()


def read_ledger(root,*,tolerate_balance=False):
    """Fresh measurement callback with the original report_common error policy.

    Each call invokes the native loader anew, including after an engine write;
    this callback never returns ledger_cache's assert-hard diagnostic policy.
    """
    from core.ledger_validation import LedgerValidationError
    result=_measurement_reader.read(root)
    errors=[error for error in result.errors if not (tolerate_balance and 'Balance' in type(error).__name__)]
    if errors:raise LedgerValidationError(errors,result.entries)
    return result.entries,result.options
