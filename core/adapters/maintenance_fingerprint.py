"""Code and installed-runtime proofs for reviewed accounting maintenance."""
from pathlib import Path
import hashlib


CODE_ROOT = Path(__file__).resolve().parents[2]


def code_hashes(repo=None):
    repo=Path(repo).resolve() if repo is not None else CODE_ROOT
    paths=sorted(p for group in ('core','config','scripts','importers') for p in (repo/group).rglob('*.py')
                 if '__pycache__' not in p.parts)
    # Fingerprint only runtime code and locked mappings. Contributor tests
    # and sample files must not change an approved maintenance plan.
    connector_root = repo / 'incake_connectors'
    for rel in ('__init__.py', 'check.py', 'catalog.json'):
        if (connector_root / rel).is_file():
            paths.append(connector_root / rel)
    return {p.relative_to(repo).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}



def runtime_fingerprint():
    import sys,platform,decimal,importlib.metadata
    packages={}
    for name in ('pdfminer.six','ibflex','PyYAML','openpyxl','python-dateutil','cryptography'):
        distribution=importlib.metadata.distribution(name);content=hashlib.sha256()
        files = 0
        for rel in sorted(distribution.files or (),key=str):
            cmap = name == 'pdfminer.six' and str(rel).endswith('.json.gz')
            if not cmap and Path(str(rel)).suffix.lower() not in ('.py','.pyd','.dll','.so'):continue
            path=Path(distribution.locate_file(rel))
            if not path.is_file():
                raise ValueError('执行所需依赖缺少可核验的文件')
            content.update(str(rel).replace('\\','/').encode('utf-8')+b'\0')
            content.update(hashlib.sha256(path.read_bytes()).digest())
            files += 1
        if name == 'pdfminer.six':
            for cmap in ('UniGB-UCS2-H', 'UniCNS-UCS2-H'):
                item = 'pdfminer/cmap/' + cmap + '.json.gz'
                if not Path(distribution.locate_file(item)).is_file():
                    raise ValueError('PDF 中文字符映射缺失')
        if not files:
            raise ValueError('执行所需依赖缺少可核验的代码')
        packages[name]=dict(version=distribution.version,code_sha256=content.hexdigest())
    context=decimal.getcontext()
    return dict(python=platform.python_version(),implementation=sys.implementation.name,
        packages=packages,decimal=dict(precision=context.prec,rounding=context.rounding,Emax=context.Emax,Emin=context.Emin))



def source_fingerprint(repo=None):
    """Pin executed entry points/configuration as well as imported Python."""
    repo=Path(repo).resolve() if repo is not None else CODE_ROOT
    result=code_hashes(repo)
    required=('import.py','config/channels.yaml','config/policy-template.yaml','requirements.txt',
              'vendor/china_bean_importers/pyproject.toml',
              'vendor/china_bean_importers/china_bean_importers/__init__.py')
    for rel in required:result[rel]=hashlib.sha256((repo/rel).read_bytes()).hexdigest()
    for path in sorted((repo/'vendor').rglob('*.py')):
        if '__pycache__' not in path.parts:result[path.relative_to(repo).as_posix()]=hashlib.sha256(path.read_bytes()).hexdigest()
    return result



def execution_runtime():
    """The source/parser packages are execution dependencies, not just versions."""
    return runtime_fingerprint()
