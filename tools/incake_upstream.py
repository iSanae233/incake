"""Read only the reviewed Git blobs. Never check out, import or execute upstream code."""
import argparse
from collections import Counter
import configparser
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from incake_connectors import check, convert
from tools import incake_compatibility as compat

FIREFLY = 'cea1aa12a6ff5332b5f69a51f409eba5cd4b5135'
YNAB = '9f3b3e89ea3d559d6c8e132d21d59659d45b7e82'
CONF = 'bank2ynab/data/bank2ynab.conf'
PILOTS = {'SG HSBC Savings Account': ('sg-hsbc-savings','deposit'),
          'SG HSBC Credit Card': ('sg-hsbc-card','credit_card'),
          'Wise': ('wise-timestamp','deposit')}


def blobs(repo, revision, pattern):
    if repo.is_symlink() or (repo/'.git').is_symlink() or not (repo/'.git').is_dir():
        raise ValueError("invalid upstream checkout")

    def git(*args):
        return subprocess.check_output(['git','--no-replace-objects','-C',str(repo),*args],
            timeout=20, stderr=subprocess.DEVNULL,
            env={'PATH':os.defpath,'GIT_CONFIG_GLOBAL':os.devnull,'GIT_CONFIG_NOSYSTEM':'1',
                 'GIT_ALLOW_PROTOCOL':'','GIT_TERMINAL_PROMPT':'0','GIT_NO_LAZY_FETCH':'1'})

    # Fixed commits. Read Git object bytes without filters, symlinks or working tree changes.
    result = {}
    for line in git('ls-tree','-rzl',revision).split(b'\0'):
        if not line:
            continue
        info, name = line.split(b'\t',1)
        name = name.decode()
        if name != 'LICENSE' and not re.fullmatch(pattern, name):
            continue
        mode, kind, oid, size = info.split()
        if (mode != b'100644' or kind != b'blob' or not 0 < int(size) <= 262144
                or '..' in Path(name).parts or name in result):
            raise ValueError('unexpected upstream entry')
        raw = git('cat-file','blob',oid.decode())
        if len(raw) != int(size):
            raise ValueError('truncated upstream entry')
        result[name] = raw
    return result


def identifier(source, locator):
    if source == 'bank2ynab' and locator in PILOTS:
        return PILOTS[locator][0]
    key = sha256((source + '/' + locator).encode()).hexdigest()[:12]
    return f'trial-{source}-{key}'


def record(raw, locator, index, section, verify):
    source = 'bank2ynab' if section else 'firefly'
    slug = identifier(source, locator)
    product = PILOTS.get(section, (None, 'deposit'))[1]
    row = compat.probe(raw, source=source, index=index, section=section, product=product)
    info = dict(source=source, locator=locator, sha256=sha256(raw).hexdigest(),
                layout_sha256=row.get('layout_sha256'), status='blocked', reasons=row['blockers'],
                assumptions=row['assumptions'])
    try:
        extras = {}
        if row['preview']:
            spec = compat.Layout.inspect(raw, section)
            if len(spec.identities) > 1:
                extras['identity_index'] = spec.identities[0]
            if 'currency-name' in spec.roles:
                extras['currency_name_is_code'] = True
        mapping = convert.convert(raw, source=source, section=section, product=product, format_id=slug,
                                  header=spec.header if row['preview'] else None, **extras)
    except convert.ConversionError as error:
        if row['preview']:
            raise
        info['reasons'] = [str(error)]
        return info, None
    if not row['preview']:
        return info, None
    encoded = (json.dumps(mapping,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode()
    csv = spec.encode(spec.movements())
    hint = 'EUR' if row['currency_hint'] else None
    expected = check.parse(encoded, csv, currency_hint=hint)
    protocol = check.date_protocol(mapping['date'])
    if verify:
        from core.adapters import csv_service
        meta = csv_service.describe(encoded)
        actual = csv_service.parse(encoded, csv, currency_hint=hint,
                                   identity_required=meta['identity_required'])
        if actual != expected or protocol != meta['date_protocol']:
            raise ValueError('service disagrees with reference')
    info.update(format_id=slug, date_example=compat.DATE_SAMPLES[spec.dates][0], status='synthetic_only', protocol=protocol, synthetic_header=bool(spec.head),
                mapping_sha256=sha256(encoded).hexdigest(), sample_sha256=sha256(csv).hexdigest(),
                needs_currency=hint is not None, identity_columns=len(spec.identities))
    return info, (encoded, csv, expected)


def run(firefly, bank2ynab, output, verify=False):
    ff = blobs(firefly, FIREFLY, r'[a-z]{2}/.+/[^/]+\.json')
    yn = blobs(bank2ynab, YNAB, re.escape(CONF))
    licenses = {'firefly':ff.pop('LICENSE'), 'bank2ynab':yn.pop('LICENSE')}
    conf = configparser.ConfigParser(interpolation=None)
    conf.read_string(yn[CONF].decode('utf-8-sig'))
    if len(ff) != 113 or len(conf.sections()) != 124 or not PILOTS.keys() <= set(conf.sections()):
        raise ValueError("unexpected inventory")
    inputs = [(ff[p],p,None) for p in sorted(ff)]
    inputs.extend((yn[CONF],name,name) for name in sorted(conf.sections()))
    rows, samples = [], {}
    for i, (raw, key, section) in enumerate(inputs, 1):
        row, sample = record(raw,key,i,section,verify)
        rows.append(row)
        if sample:
            if row['format_id'] in samples:
                raise ValueError('duplicate identifier')
            samples[row['format_id']] = (row, sample)
    if len(samples) != 180 or not all(s in samples for s, _ in PILOTS.values()):
        raise ValueError('unexpected preview inventory')
    counts = Counter(r.get('protocol',0) for r in rows)
    report = dict(commits={'firefly':FIREFLY,'bank2ynab':YNAB}, engine=sha256(Path(check.__file__).read_bytes()).hexdigest(),
                  license_sha256={k:sha256(v).hexdigest() for k,v in licenses.items()},
                  totals=dict(v1=counts[1],v2=counts[2],blocked=counts[0]), cases=rows)
    output.mkdir(exist_ok=False)
    def save(path, obj):
        path.write_text(json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2)+'\n')
    save(output/'report.json',report)
    for key, data in licenses.items():
        (output/(key+'-LICENSE.txt')).write_bytes(data)
    sources = {
        'firefly': dict(repository='https://github.com/firefly-iii/import-configurations',
                        commit=FIREFLY, license='CC BY-SA 4.0'),
        'bank2ynab': dict(repository='https://github.com/bank2ynab/bank2ynab',
                          commit=YNAB, license='MIT', path=CONF)}
    for name, source in sources.items():
        source.update(notice=licenses[name].decode(),
                      changes='Adapted column positions, date and amount rules for incake CSV trials.')
    formats = []
    for slug, (row, (mapping,csv,expected)) in samples.items():
        source = row['source']
        meta = sources[source]
        template = json.loads(mapping)
        product = template.pop('product', None)
        # Only QA fixtures contain invented header strings and a product hypothesis.
        header = template['layout'].pop('header') is not None
        label = row['locator']
        if source == 'firefly':
            country, *parts = label.removesuffix('.json').split('/')
            label = ' · '.join([country.upper(), *(part.replace('_',' ') for part in parts)])
        formats.append(dict(name=label, has_header=header, template=template, **{k:row[k] for k in
            ('source','locator','format_id','protocol','assumptions','date_example','needs_currency')}))
        folder = output/slug
        (folder/'fixtures').mkdir(parents=True)
        (folder/'mapping.json').write_bytes(mapping)
        (folder/'fixtures/sample.csv').write_bytes(csv)
        save(folder/'fixtures/expected.json',expected)
        (folder/'LICENSE.txt').write_bytes(licenses[source])
        save(folder/'review.json',dict(row, repository=meta['repository'],
             commit=meta['commit'], path=meta.get('path',row['locator']), product_hypothesis=product,
             revision=1, license=meta['license'],
             changes='Converted field rules. Synthetic samples and any headers are invented.',
             holder_verified=False, posting_verified=False, distribution_reviewed=False))
    save(output/'csv_trials.json', dict(schema=1, sources=sources, formats=formats))
    if verify:
        from core.adapters import csv_trials
        if (output/'csv_trials.json').read_bytes() != csv_trials.CATALOG.read_bytes():
            raise ValueError('bundled trial catalog differs from upstream results')
        for item in formats:
            _, (raw_mapping, data, expected) = samples[item['format_id']]
            form = dict(format_id=item['format_id'], digest=csv_trials.DIGEST,
                        product=json.loads(raw_mapping).get('product', 'deposit'),
                        encoding='utf-8-sig', decimal='.')
            if item['needs_currency']:
                form['currency'] = 'EUR'
            if item['assumptions']:
                form['confirmed'] = 'yes'
            if csv_trials.read(form, data) != expected:
                raise ValueError('trial differs from reference: ' + item['format_id'])
    return report['totals']


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    for name in ('firefly','bank2ynab','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--verify-service',action='store_true')
    args = parser.parse_args()
    print(run(args.firefly,args.bank2ynab,args.output,args.verify_service))
