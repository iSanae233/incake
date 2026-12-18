"""Compare all four Wasm operations with the Python reference, synthetic samples only."""
import base64
import json
import subprocess
import sys
from pathlib import Path
from hashlib import sha256

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.adapters import csv_worker, csv_trials, csv_facts
from incake_connectors import check, manual_csv

def cases(batch):
    for item in csv_trials.directory()['formats']:
        directory = batch / item['format_id']
        raw = (directory/'mapping.json').read_bytes()
        csv = (directory/'fixtures/sample.csv').read_bytes()
        template = item['template']
        template.update(encoding='utf-8-sig', decimal='.')
        template['layout']['has_header'] = item['has_header']
        yield 'describe', raw, b'', None, None
        yield 'statement', raw, csv, 'EUR', None
        yield 'trial', json.dumps(template).encode(), csv, 'EUR' if item['needs_currency'] else None, 'deposit'
        yield 'inspect', json.dumps(template).encode(), csv, 'EUR' if item['needs_currency'] else None, 'deposit'
    for row in ['2024-02-29,"one, two",-1.25', '2026-02-29,x,42', '2026-01-01,x,0',
                '2026-02-17,"multi\nline",1', '2026-03-04,"a""b",2','2026-01-02,x,0001']:
        yield 'manual', b'', ('Date,Description,Amount\n'+row+'\n').encode(), 'EUR','deposit'

def compare(batch):
    with subprocess.Popen(['node', ROOT / 'packaging/csv_wasm/verify.mjs'],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        for i,(op,raw,csv,currency,product) in enumerate(cases(batch),1):
            request=[op,base64.b64encode(raw).decode(),base64.b64encode(csv).decode(),currency,product]
            payload=json.dumps(request,separators=(',',':')).encode()
            proc.stdin.write(payload+b'\n')
            proc.stdin.flush()
            out=json.loads(proc.stdout.readline())
            assert out.pop('request')==sha256(payload).hexdigest()
            try:
                expected={'result':csv_worker.dispatch(request)}
            except (check.Invalid, manual_csv.Invalid) as exc:
                expected={'error':str(exc)}
            if out!=expected:
                raise ValueError((i,op,str(expected)[:200],str(out)[:200]))
        proc.stdin.close()
        assert not proc.wait(timeout=15)
        print(i, 'differential checks passed')

if __name__=='__main__':
    compare(Path(sys.argv[1]))
