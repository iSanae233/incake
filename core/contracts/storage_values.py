"""Immutable read observations. No discovery, I/O, producer trust or authority."""
from dataclasses import dataclass
from typing import Any


def _text(value,field):
    if not isinstance(value,str) or not value:raise ValueError(field+' requires an explicit string')


class ReadChangedError(OSError):
    """The bytes or membership changed while a concrete read was assembled."""


@dataclass(frozen=True)
class PhysicalRoot:
    identity:str
    def __post_init__(self):_text(self.identity,'physical root')


@dataclass(frozen=True)
class FileRef:
    physical_path:str
    root:PhysicalRoot|None=None
    original_path:str|None=None
    logical_path:str|None=None
    expand_user_env:bool=False
    def __post_init__(self):
        _text(self.physical_path,'physical path')
        if self.root is not None and not isinstance(self.root,PhysicalRoot):raise ValueError('explicit PhysicalRoot required')
        if self.original_path is not None:_text(self.original_path,'original path')
        if self.logical_path is not None:_text(self.logical_path,'logical path')
        if type(self.expand_user_env) is not bool:raise ValueError('explicit expansion mode required')


@dataclass(frozen=True)
class FileRevision:
    kind:str
    content_revision:str|None=None
    metadata:tuple[tuple[str,int],...]=()
    def __post_init__(self):
        if self.kind not in ('missing','file','directory','symlink','special','pattern','binding'):raise ValueError('unknown file kind')
        if self.content_revision is not None:_text(self.content_revision,'content revision')
        items=tuple(tuple(item) for item in self.metadata)
        if any(len(item)!=2 or not isinstance(item[0],str) or type(item[1]) is not int for item in items):raise ValueError('immutable integer metadata required')
        object.__setattr__(self,'metadata',items)


@dataclass(frozen=True)
class DirectoryMember:
    name:str
    kind:str
    def __post_init__(self):
        _text(self.name,'member name');_text(self.kind,'member kind')


@dataclass(frozen=True)
class PatternMatch:
    path:str
    ref:FileRef
    kind:str
    def __post_init__(self):
        _text(self.path,'matched path')
        if not isinstance(self.ref,FileRef):raise ValueError('typed matched ref required')
        _text(self.kind,'matched kind')


@dataclass(frozen=True)
class Dependency:
    kind:str
    ref:FileRef
    revision:FileRevision
    members:tuple[DirectoryMember,...]=()
    pattern:str|None=None
    matches:tuple[PatternMatch,...]=()
    glob_style:str='pathlib'
    def __post_init__(self):
        if not isinstance(self.ref,FileRef) or not isinstance(self.revision,FileRevision):raise ValueError('typed observation required')
        if self.kind not in ('blob','probe','directory','glob','binding'):raise ValueError('unknown observation kind')
        members=tuple(self.members)
        if any(not isinstance(item,DirectoryMember) for item in members):raise ValueError('immutable members required')
        object.__setattr__(self,'members',members)
        matches=tuple(self.matches)
        if any(not isinstance(item,PatternMatch) for item in matches):raise ValueError('immutable matches required')
        object.__setattr__(self,'matches',matches)


@dataclass(frozen=True)
class ReadKey:
    operation:str
    physical_root:PhysicalRoot|None=None
    parameters:tuple=()
    def __post_init__(self):
        _text(self.operation,'read operation')
        if self.physical_root is not None and not isinstance(self.physical_root,PhysicalRoot):raise ValueError('typed physical root required')
        if not isinstance(self.parameters,tuple):raise ValueError('immutable read parameters required')
        def immutable(value):
            return value is None or isinstance(value,(str,bytes,int,float,bool)) or isinstance(value,tuple) and all(immutable(v) for v in value)
        if not all(immutable(value) for value in self.parameters):raise ValueError('mutable read parameter')


@dataclass(frozen=True)
class ReadProof:
    key:ReadKey
    dependencies:tuple[Dependency,...]
    producer:str
    coverage_complete:bool=False
    def __post_init__(self):
        if not isinstance(self.key,ReadKey):raise ValueError('typed read key required')
        deps=tuple(self.dependencies)
        if any(not isinstance(dep,Dependency) for dep in deps):raise ValueError('typed dependencies required')
        if type(self.coverage_complete) is not bool:raise ValueError('boolean coverage flag required')
        object.__setattr__(self,'dependencies',deps)
        _text(self.producer,'observation producer')
    # Complete only for the named adapter operation, never for an arbitrary
    # caller/factory, publication transaction or a write execution ticket.


def observed_dependencies(observations):
    ""





    dependencies={}
    for observation in observations:
        if isinstance(observation,Dependency):items=(observation,)
        elif isinstance(observation,ReadProof):items=observation.dependencies
        else:raise TypeError('Dependency or ReadProof observation required')
        for item in items:dependencies.setdefault(item,None)
    return tuple(dependencies)


@dataclass(frozen=True)
class Blob:
    ref:FileRef
    data:bytes
    revision:FileRevision
    proof:ReadProof


@dataclass(frozen=True)
class DirectoryRead:
    ref:FileRef
    revision:FileRevision
    members:tuple[DirectoryMember,...]
    proof:ReadProof


@dataclass(frozen=True)
class GlobRead:
    ref:FileRef
    pattern:str
    matches:tuple[PatternMatch,...]
    proof:ReadProof


@dataclass(frozen=True)
class DecodedRead:
    value:Any
    proof:ReadProof
