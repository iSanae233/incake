"""Concrete byte/metadata/directory observations, with no write or recovery path."""
from collections import OrderedDict
from copy import deepcopy
from functools import lru_cache
import glob
import hashlib
import json
import os
from pathlib import Path
import stat
from threading import RLock
import yaml
from core.application.ports.read_storage import ReadStorage
from core.contracts import request_memo
from core.contracts.storage_values import (
    Blob,DecodedRead,Dependency,DirectoryMember,DirectoryRead,FileRef,FileRevision,
    GlobRead,PatternMatch,PhysicalRoot,ReadChangedError,ReadKey,ReadProof,
)


def _digest(data):return 'sha256:'+hashlib.sha256(data).hexdigest()


def _decode_yaml(data):
    text = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    return safe_yaml_text(text)


def safe_yaml_text(text):
    """Use PyYAML's safe constructors in both runtimes, with the legacy parser on an incompatibility."""
    loader = getattr(yaml, "CSafeLoader", None)
    if loader is not None:
        try:
            return yaml.load(text, Loader=loader)
        except yaml.YAMLError:
            pass
    return yaml.safe_load(text)


@lru_cache(maxsize=64)
def _cached_yaml(physical_path, data):
    # Include the owning file and its exact bytes; return only detached values.
    return _decode_yaml(data)


def _metadata(st):
    return tuple((name,int(getattr(st,field))) for name,field in (
        ('size','st_size'),('mtime_ns','st_mtime_ns'),('mode','st_mode'),
        ('device','st_dev'),('inode','st_ino')))


def _kind(st):
    if stat.S_ISDIR(st.st_mode):return 'directory'
    if stat.S_ISREG(st.st_mode):return 'file'
    if stat.S_ISLNK(st.st_mode):return 'symlink'
    return 'special'


def logical_path(path,*,expand_user_env=False):
    value=str(Path(path))
    if expand_user_env:
        value=os.path.expandvars(os.path.expanduser(value))
        return os.path.normpath(value if os.path.isabs(value) else os.path.join(os.getcwd(),value))
    return str(Path(value).absolute())


def file_ref(path,*,root=None,expand_user_env=False):
    """Keep original spelling and its observed binding, not only the target."""
    original=str(Path(path));logical=logical_path(original,expand_user_env=expand_user_env)
    identity=PhysicalRoot(os.path.normcase(str(Path(root).resolve()))) if root is not None else None
    return FileRef(os.path.normcase(str(Path(logical).resolve())),identity,original,logical,expand_user_env)


def _binding(ref):
    original=ref.original_path or ref.physical_path
    logical=ref.logical_path or ref.physical_path
    payload=json.dumps((original,logical,ref.physical_path,ref.expand_user_env),ensure_ascii=False).encode('utf-8')
    return Dependency('binding',ref,FileRevision('binding',_digest(payload)))


def observe_path_binding(path, physical_path):
    """Carry a request's observed spelling into a parent validation pass."""
    original = str(Path(path))
    ref = FileRef(os.path.normcase(str(physical_path)), None, original, logical_path(original))
    request_memo.observe(_binding(ref))



def _same_binding(ref):
    if ref.original_path is None:return True
    logical=logical_path(ref.original_path,expand_user_env=ref.expand_user_env)
    return logical==ref.logical_path and os.path.normcase(str(Path(logical).resolve()))==ref.physical_path


def _path(ref):
    if not isinstance(ref,FileRef):raise TypeError('FileRef required')
    path=Path(ref.physical_path)
    if not path.is_absolute():raise ValueError('explicit absolute file reference required')
    if os.path.normcase(str(path.resolve()))!=ref.physical_path:
        raise ReadChangedError('Physical path mapping changed: '+ref.physical_path)
    return path


def _probe(ref):
    try:
        value=_path(ref).stat()
        revision=FileRevision(_kind(value),None,_metadata(value))
    except (FileNotFoundError,NotADirectoryError):revision=FileRevision('missing')
    return Dependency('probe',ref,revision)


def _blob(ref):
    path=_path(ref)
    with path.open('rb') as stream:
        before=os.fstat(stream.fileno());data=stream.read();after=os.fstat(stream.fileno())
    # Content comparison catches same-size/mtime writes; identity comparison also
    # detects a path replace while the original open file remained readable.
    with path.open('rb') as stream:
        check_before=os.fstat(stream.fileno());check=stream.read();check_after=os.fstat(stream.fileno())
    current=_path(ref).stat()
    observations=[_metadata(item) for item in (before,after,check_before,check_after,current)]
    if any(item!=observations[0] for item in observations[1:]) or data!=check:
        raise ReadChangedError('File changed while reading bytes: '+ref.physical_path)
    return data,Dependency('blob',ref,FileRevision(_kind(current),_digest(data),observations[0]))


def _members(path):
    with os.scandir(path) as directory:
        return tuple(sorted((DirectoryMember(item.name,_kind(item.stat(follow_symlinks=False)))
                             for item in directory),key=lambda item:item.name))


def _directory(ref):
    path=_path(ref)
    try:before=path.stat()
    except (FileNotFoundError,NotADirectoryError):return Dependency('directory',ref,FileRevision('missing'))
    first=_members(path);after=path.stat();second=_members(path);last=_path(ref).stat()
    if _metadata(before)!=_metadata(after) or _metadata(after)!=_metadata(last) or first!=second:
        raise ReadChangedError('Directory changed while listing: '+ref.physical_path)
    payload=json.dumps([(m.name,m.kind) for m in first],ensure_ascii=False,separators=(',',':')).encode('utf-8')
    return Dependency('directory',ref,FileRevision('directory',_digest(payload),_metadata(after)),first)


def _glob_matches(ref,pattern,style="pathlib"):
    # Use pathlib's native glob semantics, including hidden files and **.
    matches=[]
    if style=='pathlib':paths=_path(ref).glob(pattern)
    elif style=='python-glob':paths=(Path(p) for p in glob.glob(os.path.join(str(_path(ref)),pattern),recursive=True))
    else:raise ValueError('unknown glob style')
    for path in paths:
        before=path.lstat();physical=os.path.normcase(str(path.resolve()));after=path.lstat()
        if _metadata(before)!=_metadata(after):raise ReadChangedError('Glob match changed while resolving: '+str(path))
        matches.append(PatternMatch(str(path.absolute()),FileRef(physical,ref.root),_kind(after)))
    return tuple(sorted(matches,key=lambda item:item.path))


def _pattern_revision(matches):
    value=[(m.path,m.ref.physical_path,m.kind) for m in matches]
    return FileRevision('pattern',_digest(json.dumps(value,ensure_ascii=False).encode('utf-8')))


def _search_directories(ref,pattern):
    """Observe search directories, not every file's bytes or an entire ledger.

    The literal prefix narrows the search. ** observes its requested subtree;
    finite patterns conservatively observe only their possible directory depth.
    Matching itself stays delegated to pathlib, not a second glob interpreter.
    """
    base=_path(ref)
    parts=Path(pattern).parts
    magic=next((i for i,part in enumerate(parts) if glob.has_magic(part)),None)
    prefix=parts[:magic] if magic is not None else parts[:-1]
    start=base.joinpath(*prefix)
    parents=[];cursor=start
    while cursor!=Path(ref.physical_path) and cursor.is_relative_to(Path(ref.physical_path)):
        parents.append(cursor);cursor=cursor.parent
    candidates=[Path(ref.physical_path),*reversed(parents)]
    recursive='**' in parts
    depth=None if recursive else max(0,len(parts)-(magic if magic is not None else len(parts))-1)
    pending=[(start,0)];seen=set()
    while pending:
        path,level=pending.pop()
        if path in seen:continue
        seen.add(path);candidates.append(path)
        if depth is not None and level>=depth:continue
        try:
            with os.scandir(path) as directory:
                children=[Path(item.path) for item in directory if item.is_dir(follow_symlinks=False)]
        except (FileNotFoundError,NotADirectoryError):continue
        pending.extend((child,level+1) for child in children)
    return tuple(dict.fromkeys(candidates))


class _BlobPool:
    def __init__(self,budget,entries):
        self.budget=budget;self.entries=entries;self.values=OrderedDict();self.bytes=0;self.lock=RLock()


_DEFAULT_BLOBS=_BlobPool(64*1024*1024,4096)


class FileReadStorage(ReadStorage):
    """A1 concrete tracked primitives. Generic application closure is unclaimed."""
    def __init__(self,*,blob_budget=64*1024*1024,max_blob_entries=4096):
        if type(blob_budget) is not int or blob_budget<0:raise ValueError('nonnegative blob budget required')
        if type(max_blob_entries) is not int or max_blob_entries<1:raise ValueError('positive blob entry budget required')
        self.blob_budget=blob_budget;self.max_blob_entries=max_blob_entries
        self._pool=_DEFAULT_BLOBS if (blob_budget,max_blob_entries)==(64*1024*1024,4096) else _BlobPool(blob_budget,max_blob_entries)

    def _remember(self,ref,data,revision):
        if not self.blob_budget or len(data)>self.blob_budget:return data
        key=(ref.physical_path,revision.content_revision)
        with self._pool.lock:
            if key in self._pool.values:
                self._pool.values.move_to_end(key);return self._pool.values[key]
            self._pool.values[key]=data;self._pool.bytes+=len(data)
            while self._pool.bytes>self.blob_budget or len(self._pool.values)>self.max_blob_entries:
                _,old=self._pool.values.popitem(last=False);self._pool.bytes-=len(old)
        return data

    def _proof(self,operation,ref,dependencies,parameters=()):
        return ReadProof(ReadKey(operation,ref.root,(ref.physical_path,*parameters)),tuple(dependencies),
                         'filesystem.'+operation+'.v1',True)

    def read_blob(self,ref):
        binding=_binding(ref);request_memo.observe(binding)
        try:data,observation=_blob(ref)
        except (FileNotFoundError,NotADirectoryError):
            request_memo.observe(_probe(ref));raise
        request_memo.observe(observation)
        value=self._remember(ref,data,observation.revision)
        return Blob(ref,value,observation.revision,self._proof('blob',ref,(binding,observation)))

    def probe(self,ref):
        request_memo.observe(_binding(ref))
        observation=_probe(ref);request_memo.observe(observation);return observation

    def list_dir(self,ref):
        binding=_binding(ref);request_memo.observe(binding)
        observation=_directory(ref);request_memo.observe(observation)
        return DirectoryRead(ref,observation.revision,observation.members,self._proof('directory',ref,(binding,observation)))

    def expand_glob(self,ref,pattern,*,style="pathlib"):
        if not isinstance(pattern,str) or not pattern or (Path(pattern).is_absolute() and style=='pathlib'):raise ValueError('relative pathlib glob pattern required')
        binding=_binding(ref);request_memo.observe(binding)
        directories=_search_directories(ref,pattern)
        observations=tuple(_directory(file_ref(path,root=ref.root.identity if ref.root else None)) for path in directories)
        first=_glob_matches(ref,pattern,style)
        if first!=_glob_matches(ref,pattern,style) or any(_directory(item.ref)!=item for item in observations):
            raise ReadChangedError('Glob inputs changed while enumerating: '+ref.physical_path)
        members=tuple(DirectoryMember(item.path,item.kind) for item in first)
        match=Dependency('glob',ref,_pattern_revision(first),members,pattern,first,style)
        for item in (*observations,match):request_memo.observe(item)
        return GlobRead(ref,pattern,first,
                        self._proof('glob',ref,(binding,*observations,match),(pattern,style)))

    def read_yaml(self,ref):
        blob=self.read_blob(ref)
        # Exactly Path.read_text(encoding='utf-8', newline=None) text semantics.
        if self._pool is _DEFAULT_BLOBS and len(blob.data) <= 512 * 1024:
            value = deepcopy(_cached_yaml(ref.physical_path, blob.data))
        else:
            value = _decode_yaml(blob.data)
        proof=self._proof('yaml.utf8-universal',ref,blob.proof.dependencies)
        if not self.valid(proof):raise ReadChangedError('YAML input changed during decoding: '+ref.physical_path)
        return DecodedRead(value,proof)

    def valid(self,proof):
        """Freshly compare observed facts. Does not bless a caller or grant writes."""
        # A verification pass owns these samples only until it returns. Reuse
        # identical physical file observations across expanded/logical aliases;
        # the next pass still rereads content and every original binding.
        bindings={};blobs={}
        blob_paths={item.ref.physical_path for item in proof.dependencies if item.kind=='blob'}
        for item in proof.dependencies:
            try:
                binding_key=(item.ref.original_path,item.ref.logical_path,item.ref.physical_path,item.ref.expand_user_env)
                if binding_key not in bindings:bindings[binding_key]=_same_binding(item.ref)
                if not bindings[binding_key]:return False
                if item.kind=='binding':current=_binding(item.ref)
                elif item.kind=='blob' or item.kind=='probe' and item.ref.physical_path in blob_paths:
                    if item.ref.physical_path not in blobs:blobs[item.ref.physical_path]=_blob(item.ref)[1].revision
                    revision=blobs[item.ref.physical_path]
                    current=Dependency(item.kind,item.ref,revision if item.kind=='blob' else FileRevision(revision.kind,None,revision.metadata))
                elif item.kind=='probe':current=_probe(item.ref)
                elif item.kind=='directory':current=_directory(item.ref)
                elif item.kind=='glob':
                    matches=_glob_matches(item.ref,item.pattern,item.glob_style)
                    current=Dependency('glob',item.ref,_pattern_revision(matches),tuple(DirectoryMember(match.path,match.kind) for match in matches),item.pattern,matches,item.glob_style)
                else:return False
            except (FileNotFoundError,NotADirectoryError,ReadChangedError):return False
            if current!=item:return False
        return True

    def cache_stats(self):
        with self._pool.lock:return dict(bytes=self._pool.bytes,entries=len(self._pool.values),budget=self.blob_budget,entry_budget=self.max_blob_entries)
