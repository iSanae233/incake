"""Offline internal distribution inventory. Never import the app or installed packages.

Example: python -IB packaging/third_party_notices.py --site-packages STAGED_SITE
  --runtime STAGED_PYTHON --output NEW_DIRECTORY
Exit 1 means review is outstanding, even when all three files were generated.
Only supply isolated code-only staging directories. No host discovery.
"""
from __future__ import annotations

import argparse
from email.parser import BytesHeaderParser
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import quote


ROOT = Path(__file__).resolve().parents[1]
SUPPLEMENTS = Path(__file__).resolve().with_name('notice_sources')
INTER = '693b77d4f32ee9b8bfc995589b5fad5e99adf2832738661f5402f9978429a8e3'
NOTICE = re.compile(r'^(?:licen[cs]es?|notice|copying|copyright)(?:[._-].*)?$', re.I)
NATIVE = re.compile(r'(?:\.(?:dylib|pyd|exe|dll|jar|node|so(?:\.\d+)*)|^python(?:\d+(?:\.\d+)*)?)$', re.I)
PRIVATE = re.compile(r'(?:/(?:Users|home|private/var|var/folders|tmp)/|(?<![A-Z])[A-Z]:[\\/]|file://|\.git/|\x00)', re.I)


def read(base, relative):
    base = Path(base)
    relative = Path(relative)
    path = base / relative
    if (base.is_symlink() or relative.anchor or '..' in relative.parts
            or path.resolve() != base.resolve() / relative or path.is_symlink()
            or not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("notice input is missing or redirected")
    return path.read_bytes()


def safe(text):
    if PRIVATE.search(text):
        raise ValueError("local paths or private metadata in notice")
    return text


def notice_text(raw):
    text = safe(raw.decode('utf-8-sig')).replace('\r\n', '\n').strip('\n')
    if not text.strip():
        raise ValueError("empty notice")
    return text


def supplement(name):
    return notice_text(read(SUPPLEMENTS, name + '.txt'))


def component(kind, name, version='', label='', *, digest=None):
    if (not re.fullmatch(r'[@A-Za-z0-9][A-Za-z0-9_@.+/-]*', name)
            or '..' in name or not re.fullmatch(r'[A-Za-z0-9!_.+-]*', version)):
        raise ValueError("invalid component identity")
    ref = f'{kind}:{name}@{version}'
    item = {'type': 'file' if kind == 'native' else 'library', 'name': name, 'bom-ref': ref}
    if version:
        item['version'] = version
    if kind in ('npm', 'pypi'):
        item['purl'] = f'pkg:{kind}/{quote(name, safe="/")}@{quote(version, safe="")}'
    if digest:
        item['hashes'] = [{'alg': 'SHA-256', 'content': digest}]
    if label:
        item['licenses'] = [{'license': {'name': safe(label)}}]
    return item


def _license_files(base, folder, *, recursive=False):
    directory = base / folder
    files = directory.rglob('*') if recursive else directory.iterdir()
    return [notice_text(read(base, p.relative_to(base))) for p in sorted(files)
            if NOTICE.fullmatch(p.name) and not p.is_dir()]


def _has_license(texts):
    return any(len(t) >= 320 and re.search(
        r'permission is|redistribution|grants?|licensed|license agreement|licence agreement|'
        r'without warranty|all rights reserved|license version|hereby permits', t, re.I)
        for t in texts)


def _frontend(root):
    """Include helpers emitted into production JavaScript by the build tools."""
    web = Path(root) / 'web'
    packages = json.loads(read(web, 'package-lock.json'))['packages']
    for dep in packages[''].get('dependencies', {}):
        entry = packages.get('node_modules/' + dep)
        if not entry or entry.get('dev'):
            raise ValueError('missing production npm dependency')
    for key, locked in sorted(packages.items()):
        if not key or (locked.get('dev') and key not in (
                'node_modules/tailwindcss', 'node_modules/vite', 'node_modules/rolldown')):
            continue
        if not re.fullmatch(r'(?:node_modules/(?:@[\w.-]+/)?[\w.-]+/)*node_modules/(?:@[\w.-]+/)?[\w.-]+', key):
            raise ValueError('invalid npm package path')
        name = key.rsplit('node_modules/', 1)[1]
        package = json.loads(read(web, Path(key) / 'package.json'))
        if (package.get('name') != name or package.get('version') != locked['version']
                or not locked.get('license') or package.get('license') != locked['license']):
            raise ValueError('installed npm package differs from lockfile')
        texts = _license_files(web, Path(key))
        if name == 'rolldown':
            # The runtime includes CommonJS interop. Upstream also credits
            # Rollup contributors and Evan Wallace in a separate file.
            files = [read(web, Path(key) / n) for n in ('LICENSE', 'THIRD-PARTY-LICENSE')]
            if locked['version'] not in {'1.2.1', '1.2.19'} or [sha256(data).hexdigest() for data in files] != [
                '23ecfff35a5a2e80d92142f75228912c3b1abc4b5a8337a821ff4397e2f9f734',
                'a877291d800ed43692f3f9ae09d8e01cc6f7293ad39d43896059c188ffbb8b7c',
            ]:
                raise ValueError('unreviewed rolldown helper notices')
            texts.append(notice_text(files[1]))
        if name == 'vite':
            # Only the preload helper is in the app. The rest covers the build tool itself.
            texts = [text.partition('# Licenses of bundled dependencies')[0].rstrip() for text in texts]
        if not _has_license(texts) or (name == 'lucide-react' and not all(
                word in '\n'.join(texts) for word in ('ISC License', 'Feather', 'MIT License'))):
            raise ValueError('incomplete frontend license for ' + name)
        yield component('npm', name, locked['version'], locked['license']), texts
    if (web / 'components.json').is_file():
        # These components live in source control, outside the npm lock.
        text = read(SUPPLEMENTS, 'shadcn-ui.txt')
        digest = sha256(text).hexdigest()
        if digest != '1564074e13439397221ffd522e2e504d56561994a23d371aa5e3ad43e4f5423f':
            raise ValueError('changed shadcn/ui license')
        yield component('source', 'shadcn/ui', label='MIT'), [notice_text(text)]
    font = read(root, 'scripts/webstatic/InterVariable.woff2')
    if sha256(font).hexdigest() != INTER:
        raise ValueError('Inter font bytes need a new attribution check')
    yield component('font', 'Inter', label='OFL-1.1', digest=INTER), [supplement('inter-ofl')]


def _render(parts):
    rows = ['Third-party notices', 'Scope: dependency and asset inventory. Third-party terms follow.']
    for item, texts in parts:
        if texts:
            rows.extend(['', item['name'] + (' ' + item['version'] if 'version' in item else ''), '', *texts])
    return (safe('\n'.join(rows)) + '\n').encode('utf-8')


def frontend_notices(root) -> bytes:
    """Return UTF-8 notices for the application UI, never the host environment."""
    return _render(_frontend(Path(root)))


# File-level terms accompany the package-wide declarations. Copy only the
# reviewed header ranges, never arbitrary Python code into a notice.
HEADERS = {
    ('cffi', '2.1.1'): (
        ('cffi/_cffi_gen_src.py', 'c94479de91526ec6b7b2c17bfd53aa5d368a78be402531ccfddc99f48198f6cc', 1, 27),
    ),
    ('pdfminer-six', '20260107'): (
        ('pdfminer/fontmetrics.py', 'cd9b9342117ab5a9217f19eb993b5d32ac4e0d686ca04bb3fc47d1289cbddd47', 12, 27),
        ('pdfminer/glyphlist.py', '5df0dc8d1dc9780f2b11ac077d346ddcfb350c93a7ef6f86683ec414c5567269', 16, 46),
    ),
}


def _embedded_notices(site, name, version):
    for path, digest, start, end in HEADERS.get((name, version), ()):
        data = read(site, path)
        if sha256(data).hexdigest() != digest:
            raise ValueError("review changed embedded notice: " + path)
        yield path + '\n\n' + notice_text(b'\n'.join(data.splitlines()[start - 1:end]))


def _python(site, reviews):
    for folder in sorted(site.glob('*.dist-info')):
        raw = read(site, folder.name + '/METADATA')
        meta = BytesHeaderParser().parsebytes(raw)
        name = re.sub(r'[-_.]+', '-', meta['Name']).lower()
        version = meta['Version']
        label = str(meta.get('License-Expression') or meta.get('License') or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9() ._+-]{1,96}', label):
            label = ''
        item = component('pypi', name, version, label)
        ref = item['bom-ref']
        texts = _license_files(site, Path(folder.name), recursive=True)
        texts.extend(_embedded_notices(site, name, version))
        item['properties'] = [{'name': 'incake:metadata-sha256', 'value': sha256(raw).hexdigest()}]
        if name == 'proxy-tools' and version == '0.1.0':
            reviews.append([ref, 'metadata-MIT-versus-source-BSD'])
            if sha256(read(site, 'proxy_tools/__init__.py')).hexdigest() == (
                    'd1539d95e1a713c068ca81d42e047b2c76568964cf277596d4e19efb22f476be'):
                texts.append('Package metadata says MIT. The distributed module identifies BSD. '
                             'The following notice is from the matching upstream source.\n\n'
                             + supplement('proxy-tools'))
            else:
                raise ValueError('unreviewed proxy-tools source')
            item.pop('licenses', None)
        if not texts and (name, version) in {
            ('pyobjc-core', '13.1'), ('pyobjc-framework-coreml', '13.1'),
            ('pyobjc-framework-uniformtypeidentifiers', '13.1'),
            ('pyobjc-framework-security', '13.0'), ('pyobjc-framework-vision', '13.0'),
        }:
            texts.append(supplement('pyobjc'))
        if not texts and version == '3.2.1' and name in {
            'winrt-runtime', 'winrt-windows-foundation', 'winrt-windows-foundation-collections',
            'winrt-windows-globalization', 'winrt-windows-graphics-imaging',
            'winrt-windows-media-ocr', 'winrt-windows-storage-streams',
        }:
            texts.append(supplement('pywinrt'))
        if name == 'certifi' and label == 'MPL-2.0':
            texts.append(supplement('mpl-2.0'))
            reviews.append([ref, 'review-source-availability'])
        for owner, file in [('babel', 'babel/locale-data/LICENSE.unicode'),
                            ('werkzeug', 'werkzeug/debug/shared/ICON_LICENSE.md')]:
            if name == owner and (site / file).is_file():
                texts.append(notice_text(read(site, file)))
        if not _has_license(texts):
            reviews.append([ref, 'missing-license-text'])
        if not label or label == 'Dual License' or re.search(r'GPL|\b(?:AND|OR)\b', label):
            reviews.append([ref, 'review-license-identification'])
        if name in {'cryptography', 'pyobjc-core', 'lxml', 'pywebview', 'pdfminer-six', 'pyyaml'}:
            reviews.append([ref, 'review-embedded-libraries-and-data'])
        yield item, texts


def inventory(root, site, runtime=None):
    """A component inventory, not an approval or a claim about the final binary."""
    root, site = Path(root), Path(site)
    if not site.is_dir() or site.is_symlink():
        raise ValueError('expected a staged site-packages directory')
    reviews = []
    parts = list(_frontend(root))
    for name, version, source in [
            ('china-bean-importers-patch', '0.0.7', 'vendor/china_bean_importers/LICENSE'),
            ('tariochbctools-adapted-excerpts', '1.6.3', 'importers/LICENSE-tariochbctools.txt')]:
        entry = component('source', name, version, 'MIT')
        parts.append((entry, [notice_text(read(root, source))]))
        reviews.append([entry['bom-ref'], 'review-patch-provenance'])
    packages = list(_python(site, reviews))
    if not packages:
        raise ValueError('no staged Python distributions')
    parts.extend(packages)
    native_roots = [('site', site)]
    if runtime:
        runtime = Path(runtime)
        if not runtime.is_dir() or runtime.is_symlink():
            raise ValueError('expected a staged interpreter')
        native_roots.append(('runtime', runtime))
        texts = [notice_text(read(runtime, p.relative_to(runtime)))
                 for p in sorted([*runtime.glob('LICENSE*'), *runtime.glob('lib/python*/LICENSE*')])
                 if p.is_file()]
        parts.append((component('runtime', 'CPython'), texts))
        if not _has_license(texts):
            reviews.append(['runtime:CPython', 'missing-license-text'])
        reviews.append(['runtime:CPython', 'review-interpreter-and-static-libraries'])
    else:
        reviews.append(['runtime:CPython', 'interpreter-not-in-scope'])
    for scope, folder in native_roots:
        for path in sorted(folder.rglob('*')):
            if scope == 'runtime' and path.is_relative_to(site):
                continue
            if path.is_dir() or not NATIVE.search(path.name):
                continue
            if (path.is_symlink() and scope == 'runtime' and path.name in ('python', 'python3')
                    and path.resolve().is_relative_to(folder.resolve())):
                continue  # local interpreter aliases
            rel = path.relative_to(folder)
            digest = sha256(read(folder, rel)).hexdigest()
            entry = component('native', scope + '/' + rel.as_posix(), digest=digest)
            reviews.append([entry['bom-ref'], 'review-native-redistribution'])
            parts.append((entry, []))
    marks = json.loads(read(root, 'web/src/assets/channels/sources.json'))
    for mark in marks['assets']:
        name = mark['file']
        if not re.fullmatch(r'[a-z0-9-]+[.](?:svg|jpg)', name):
            raise ValueError('invalid brand asset')
        digest = sha256(read(root, 'web/src/assets/channels/' + name)).hexdigest()
        if digest != mark['sha256']:
            raise ValueError('brand asset differs from inventory')
        item = component('brand', name, digest=digest)
        item['type'] = 'file'
        reviews.append([item['bom-ref'], 'review-trademark-and-artwork'])
        parts.append((item, []))
    by_ref = {}
    for entry, texts in parts:
        ref = entry['bom-ref']
        if ref in by_ref and by_ref[ref] != (entry, texts):
            raise ValueError('conflicting component identity')
        by_ref[ref] = entry, texts
    bom = dict(bomFormat='CycloneDX', specVersion='1.6', version=1,
               components=[e for e, _ in by_ref.values()])
    review = dict(scope='Internal staging inventory. No release approval.',
                  release_approved=False, components=len(by_ref), findings=reviews)
    return _render(by_ref.values()), bom, review


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--site-packages', type=Path, required=True)
    parser.add_argument('--runtime', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    notices, bom, review = inventory(args.root, args.site_packages, args.runtime)
    args.output.mkdir(parents=True, exist_ok=False)
    for name, obj in [('THIRD_PARTY_NOTICES.txt', notices), ('sbom.cdx.json', bom), ('review.json', review)]:
        payload = obj if isinstance(obj, bytes) else (safe(json.dumps(obj, sort_keys=True, indent=2)) + '\n').encode()
        (args.output / name).write_bytes(payload)
    print(f"{review['components']} components, {len(review['findings'])} items for review")
    return int(bool(review['findings']))


if __name__ == '__main__':
    raise SystemExit(main())
