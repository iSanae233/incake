""
from core.composition.ledger_queries import queries
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import sys
import json
import os
import time
from datetime import date
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))

import pytest

from core import accounts_registry as registry, booking, setup, wallet_accounts as wa
from core import uploads
from config import channels


@pytest.fixture
def root(tmp_path):
    (tmp_path/'config').mkdir()
    (tmp_path/'accounts.bean').write_text(
        booking.MARK_ACCOUNTS_IN+'\n'+booking.MARK_ACCOUNTS_OUT+'\n', encoding='utf-8')
    return tmp_path


def body(root, channel='wechat', key='once', **kwargs):
    return dict(channel=channel,revision=wa.revision(root),idempotency_key=key,**kwargs)


def hashes(root):
    return {p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob('*') if p.is_file()}


@pytest.mark.parametrize('channel', ['alipay_cn','wechat','alipayhk'])
def test_create_many_zero_balance_instances_and_replay(root,channel):
    ids=[]
    for n in range(3):
        request=body(root,channel,key=str(n),label='同名 {钱包}',note=f'Wallet {n}')
        result,created=wa.create(root,request, queries=queries)
        assert created and result['created'] and result['revision']==wa.revision(root)
        ids.append(result['asset']['account_id'])
        before=hashes(root)
        assert wa.create(root,request, queries=queries)==(result,False)
        assert hashes(root)==before
    assert len(set(ids))==3
    assets=setup.valid_assets(root)
    assert len({a for x in assets for a in setup.asset_accounts(x)})==3*{'alipay_cn':4,'wechat':2,'alipayhk':1}[channel]
    assert all(':Wallets:' in a and not a.startswith('Assets:CN:Alipay:')
               for x in assets for a in setup.asset_accounts(x))
    rows=registry.generate(root)
    assert {r['id'] for r in rows}==set(ids)
    assert {r['id']:r['note'] for r in rows} == {account_id:f'Wallet {n}' for n,account_id in enumerate(ids)}
    assert all(r['status']=='active' and r['name']=='同名 {钱包}' for r in rows)
    assert not (root/'opening.bean').exists()
    clean,_=setup.prepare(root,[setup.instance_view(a,root) for a in assets])
    assert {setup.instance_key(x) for x in clean}=={setup.instance_key(x) for x in assets}


def test_stale_and_conflicting_retries_do_not_change_any_file(root):
    request=body(root)
    wa.create(root,request, queries=queries)
    before=hashes(root)
    for change in ({'label':'changed'}, {'idempotency_key':'new'}):
        with pytest.raises(wa.WalletError) as error:
            wa.create(root,{**request,**change}, queries=queries)
        assert error.value.status==409
        assert hashes(root)==before


def test_threaded_duplicate_retry_has_one_identity(root):
    request=body(root)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(lambda _:wa.create(root,request, queries=queries),range(3)))
    assert sum(created for _,created in results)==1
    assert len({r['asset']['account_id'] for r,_ in results})==1
    assert len(setup.valid_assets(root))==1


def test_wallet_files_cannot_recover_or_publish_with_another_root_lock(root, tmp_path):
    from core.adapters.wallet_create_transaction import WalletCreateFiles

    other = tmp_path / "other"
    other.mkdir()
    writes = []
    files = WalletCreateFiles(root, lambda path, data: writes.append((path, data)))
    with wa.locked(other):
        with pytest.raises(wa.WalletError, match="持久锁"):
            files.recover()
        with pytest.raises(wa.WalletError, match="持久锁"):
            files.commit(wa.revision(root), "key", "fingerprint", {}, {}, {})
    assert not writes
    assert not (root / wa.JOURNAL).exists()


def test_failure_during_commit_rolls_back_accounts_setup_registry(root,monkeypatch):
    before=hashes(root);original=wa._atomic;calls=[]
    def fail_once(path,data):
        calls.append(str(path))
        if len(calls)==3:
            raise OSError('synthetic disk failure')
        return original(path,data)
    monkeypatch.setattr(wa,'_atomic',fail_once)
    with pytest.raises(OSError):wa.create(root,body(root), queries=queries)
    assert hashes(root)==before


def test_interrupted_commit_is_recoverable_on_the_next_retry(root,monkeypatch):
    original=wa._atomic;calls=[];request=body(root)
    def stop_once(path,data):
        calls.append(str(path))
        if len(calls)==3:raise KeyboardInterrupt()
        return original(path,data)
    monkeypatch.setattr(wa,'_atomic',stop_once)
    with pytest.raises(KeyboardInterrupt):wa.create(root,request, queries=queries)
    with pytest.raises(wa.WalletError):wa.assert_ready(root)
    monkeypatch.setattr(wa,'_atomic',original)
    result,created=wa.create(root,request, queries=queries)
    assert created and result['asset']['account_id']
    assert len(setup.valid_assets(root))==1
    wa.assert_ready(root)


def test_unsafe_manual_accounts_refused_without_snippet_success(root):
    (root/'accounts.bean').write_text('2000-01-01 open Assets:Manual CNY\n',encoding='utf-8')
    before=hashes(root)
    with pytest.raises(wa.WalletError):wa.create(root,body(root), queries=queries)
    assert hashes(root)==before


def test_other_sources_are_not_implicitly_repeatable(root):
    with pytest.raises(wa.WalletError) as error:wa.create(root,body(root,'ibkr'), queries=queries)
    assert error.value.field=='channel'


def test_existing_wallet_ids_and_accounts_are_preserved(root):
    old=[dict(channel='alipay_cn',label='旧支付宝'),dict(channel='wechat',slot='main',label='旧微信'),
         dict(channel='wechat',slot='alt',label='旧微信小号'),dict(channel='alipayhk',label='旧香港钱包')]
    setup._write(root,dict(version=1,assets=old))
    booking.save_accounts(root,setup.account_decls_for(old,'2020-01-01'), queries=queries)
    doc=registry.generate_doc(root);registry.save(root,doc['accounts'],doc['next_id'])
    originals={r['id']:r for r in registry.generate(root)}
    wa.create(root,body(root), queries=queries)
    current={r['id']:r for r in registry.generate(root)}
    assert all(current[rid]==row for rid,row in originals.items())
    assert setup.valid_assets(root)[:4]==old
    with pytest.raises(setup.SetupError):setup.prepare(root,old)


@pytest.mark.parametrize('channel,extension', [('alipay_cn','.csv'),('wechat','.xlsx'),('alipayhk','.pdf')])
def test_uploads_are_scoped_to_the_exact_new_instance(root,channel,extension):
    a,_=wa.create(root,body(root,channel,key='a'), queries=queries)
    b,_=wa.create(root,body(root,channel,key='b'), queries=queries)
    aid,bid=a['asset']['account_id'],b['asset']['account_id']
    with pytest.raises(uploads.UploadError) as ambiguous:
        uploads.save(root,'2026-10',channel,'source'+extension,b'unique bytes')
    assert {x['account_id'] for x in ambiguous.value.options}=={aid,bid}
    first=uploads.save(root,'2026-10',channel,'source'+extension,b'unique bytes',account_id=aid)
    assert aid in first['name'] and first['account_id']==aid
    assert channels.wallet_filename(first['name'])['account_id']==aid
    assert channels.filename_month(first['name'])=='2026-10'
    assert channels.owner_of(first['name'])[0]['id']==channel
    with pytest.raises(uploads.UploadError) as duplicate:
        uploads.save(root,'2026-10',channel,'source'+extension,b'unique bytes',account_id=bid)
    assert duplicate.value.status==409
    second=uploads.save(root,'2026-10',channel,'source'+extension,b'different bytes',account_id=bid)
    assert second['name']!=first['name']
    again=uploads.save(root,'2026-10',channel,'source'+extension,b'unique bytes',account_id=aid)
    assert again['name']==first['name']
    state=uploads.state(root,'2026-10')
    assert state['complete'] and len(state['channels'])==2
    assert {x['account_id'] for x in state['channels']}=={aid,bid}
    assert not state['unknown']


def test_upload_rejects_a_conflicting_channel_and_stable_id(root):
    result,_=wa.create(root,body(root), queries=queries)
    with pytest.raises(uploads.UploadError):
        uploads.save(root,'2026-10','alipay_cn','source.csv',b'x',account_id=result['asset']['account_id'])


def test_http_creation_replays_before_revision_validation(root,monkeypatch):
    import sys
    from pathlib import Path
    from flask import Flask
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
    import api_ops
    from scripts import api_routes
    monkeypatch.setattr(api_routes,'_root',lambda:root)
    app=Flask(__name__)
    api_ops.register(app,root,scripts_root=root)
    client=app.test_client()
    initial=client.get('/api/setup')
    assert initial.status_code==200 and initial.json['revision']==wa.revision(root)
    assert initial.json['funding_accounts']==[]
    request=body(root)
    first=client.post('/api/setup/assets',json=request)
    assert first.status_code==201
    replay=client.post('/api/setup/assets',json=request)
    assert replay.status_code==200 and replay.json==first.json
    stale=client.post('/api/setup/assets',json={**request,'idempotency_key':'other'})
    assert stale.status_code==409 and stale.json['field']=='revision'
    catalog=client.get('/api/catalog').json['channels']
    assert {c['id'] for c in catalog if c['instance_mode']=='multiple'}==set(channels.MULTIPLE_WALLETS)
    assert [x['account_id'] for x in client.get('/api/setup').json['funding_accounts']]==[first.json['asset']['account_id']]


def test_root_revision_and_retry_receipt_do_not_cross_identical_ledger_copies(root,tmp_path):
    request=body(root)
    result,_=wa.create(root,request, queries=queries)
    other=root.parent/(root.name+'-another-ledger')
    shutil.copytree(root,other)
    assert wa.revision(other)!=wa.revision(root)
    before=hashes(other)
    with pytest.raises(wa.WalletError) as error:wa.create(other,request, queries=queries)
    assert error.value.status==409 and hashes(other)==before


def test_future_source_is_not_requested_or_a_parser_dependency_for_an_earlier_month(root):
    from functools import partial
    from core.application.source_history import alipayhk_dependencies as _alipayhk_dependencies
    from core.composition.source_reads import files as source_reads
    alipayhk_dependencies = partial(_alipayhk_dependencies, source_reads=source_reads)
    before=alipayhk_dependencies(root,'2026-08')
    wa.create(root,body(root,'wechat',opened_on='2026-10-01'),queries=queries)
    assert uploads.state(root,'2026-08')['channels']==[]
    assert alipayhk_dependencies(root,'2026-08')==before
    assert len(uploads.state(root,'2026-10')['channels'])==1


def _process_env(root, number, separate):
    folder = root.parent / (root.name + '-client-' + str(number if separate else 0))
    folder.mkdir(exist_ok=True)
    return dict(os.environ, TEMP=str(folder), TMP=str(folder), LOCALAPPDATA=str(folder),
                LEDGER_DATA_HOME=str(folder/'home'), PYTHONDONTWRITEBYTECODE='1')


def _wait_marker(path, process):
    deadline = time.monotonic() + 15
    while not path.exists():
        assert process.poll() is None, 'Child exited before its synchronization marker'
        assert time.monotonic() < deadline, 'Child did not reach its synchronization marker'
        time.sleep(.02)


@pytest.mark.parametrize('different_temp', [False, True])
def test_two_process_retries_allocate_one_wallet(root, different_temp):
    request=body(root)
    script=('import sys,json;from core.wallet_accounts import create;'
            'from core.composition.ledger_queries import queries;'
            'result,created=create(sys.argv[1],json.loads(sys.argv[2]),queries=queries);'
            'print(json.dumps([result["asset"]["account_id"],created]))')
    outputs=[root.parent/(root.name+f'-process-{n}.log') for n in range(2)]
    handles=[p.open('wb') for p in outputs]
    processes=[]
    try:
        processes=[subprocess.Popen([sys.executable,'-B','-X','utf8','-c',script,str(root),json.dumps(request)],
                    cwd=Path(__file__).resolve().parents[1],stdout=handle,stderr=subprocess.STDOUT,
                    env=_process_env(root,n,different_temp))
                   for n,handle in enumerate(handles)]
        assert all(p.wait(timeout=30)==0 for p in processes)
    finally:
        for p in processes:
            if p.poll() is None:p.kill();p.wait()
        for handle in handles:handle.close()
    values=[json.loads(p.read_text(encoding='utf-8').strip().splitlines()[-1]) for p in outputs]
    assert len({v[0] for v in values})==1 and sum(v[1] for v in values)==1


@pytest.mark.parametrize('different_temp,uppercase_root', [(False,False),(True,False),(True,True)])
def test_root_lock_excludes_other_process_without_touching_ledger(root,different_temp,uppercase_root):
    if uppercase_root and os.name != 'nt':
        pytest.skip('Case aliases are a Windows filesystem property')
    before = hashes(root)
    side = root.parent / (root.name+'-lock-signals')
    side.mkdir()
    script = '''
import sys,time
from pathlib import Path
from core.wallet_accounts import locked
root,side,role=sys.argv[1:]
side=Path(side)
(side/(role+'-ready')).touch()
with locked(root):
    with locked(root):
        (side/(role+'-entered')).touch()
        if role=='first':
            deadline=time.monotonic()+12
            while not (side/'release').exists():
                if time.monotonic()>deadline:raise TimeoutError('Parent did not release lock')
                time.sleep(.02)
'''
    processes=[];handles=[]
    try:
        for n,role in enumerate(('first','second')):
            handle=(side/(role+'.log')).open('wb');handles.append(handle)
            processes.append(subprocess.Popen(
                [sys.executable,'-B','-X','utf8','-c',script,
                 str(root).upper() if n and uppercase_root else str(root),str(side),role],
                cwd=Path(__file__).resolve().parents[1],stdout=handle,stderr=subprocess.STDOUT,
                env=_process_env(root,n,different_temp)))
            _wait_marker(side/(role+'-ready'),processes[-1])
            if n==0:
                _wait_marker(side/'first-entered',processes[-1])
        time.sleep(.3)
        assert processes[1].poll() is None
        assert not (side/'second-entered').exists()
        (side/'release').touch()
        assert all(p.wait(timeout=15)==0 for p in processes)
        assert (side/'second-entered').exists()
    finally:
        (side/'release').touch()
        for p in processes:
            if p.poll() is None:p.kill();p.wait()
        for handle in handles:handle.close()
    assert hashes(root)==before
    assert not any(p.name=='ledger-wallet-locks' for p in root.parent.glob(root.name+'-client-*/*'))


@pytest.mark.parametrize('interruption', ['terminated','rollback'])
def test_other_temp_process_recovers_interrupted_writer_and_replays_once(root,interruption):
    request=body(root)
    before=hashes(root)
    side=root.parent/(root.name+'-recovery-signals');side.mkdir()
    script='''
import json,sys,time
from pathlib import Path
from core import wallet_accounts as wa
from core.composition.ledger_queries import queries
root,side,mode,body=sys.argv[1:]
root,side=Path(root),Path(side)
if mode!='retry':
    original=wa._atomic
    calls=[]
    def interrupt(path,data):
        calls.append(str(path))
        if len(calls)==3:
            (side/'interrupted').touch()
            if mode=='terminated':
                time.sleep(20)
                raise TimeoutError('Parent did not terminate interrupted writer')
            raise OSError('Synthetic commit failure')
        return original(path,data)
    wa._atomic=interrupt
(side/(mode+'-ready')).touch()
try:
    response,created=wa.create(root,json.loads(body),queries=queries)
except OSError:
    if mode!='rollback':raise
    assert not (root/wa.JOURNAL).exists()
    print('ROLLED_BACK',flush=True)
else:
    print(json.dumps([response['asset']['account_id'],created]),flush=True)
'''
    processes=[];handles=[]
    def launch(mode,n):
        handle=(side/(mode+'.log')).open('wb');handles.append(handle)
        proc=subprocess.Popen([sys.executable,'-B','-X','utf8','-c',script,str(root),str(side),mode,json.dumps(request)],
            cwd=Path(__file__).resolve().parents[1],stdout=handle,stderr=subprocess.STDOUT,
            env=_process_env(root,n,True))
        processes.append(proc)
        return proc
    try:
        writer=launch(interruption,0)
        _wait_marker(side/'interrupted',writer)
        if interruption=='terminated':
            # The second process waits on the same mutex before its owner dies.
            retry=launch('retry',1)
            _wait_marker(side/'retry-ready',retry)
            time.sleep(.3)
            assert retry.poll() is None
            assert (root/wa.JOURNAL).exists()
            writer.kill();writer.wait(timeout=10)
        else:
            assert writer.wait(timeout=15)==0
            assert hashes(root)==before
            retry=launch('retry',1)
        assert retry.wait(timeout=20)==0
    finally:
        for p in processes:
            if p.poll() is None:p.kill();p.wait()
        for handle in handles:handle.close()
    rid,created=json.loads((side/'retry.log').read_text(encoding='utf-8').strip().splitlines()[-1])
    assert created and len(setup.valid_assets(root))==1
    assert not (root/wa.JOURNAL).exists()
    after=hashes(root)
    response,recreated=wa.create(root,request, queries=queries)
    assert not recreated and response['asset']['account_id']==rid
    assert hashes(root)==after


def test_legacy_get_setup_account_ids_roundtrip_to_the_same_paths(root,monkeypatch):
    from flask import Flask
    import api_ops
    from scripts import api_routes
    old=[dict(channel='alipay_cn',label='旧支付宝'),dict(channel='wechat',slot='main',label='旧微信'),
         dict(channel='wechat',slot='alt',label='旧小号'),dict(channel='alipayhk',label='旧香港钱包')]
    setup._write(root,dict(version=1,assets=old))
    booking.save_accounts(root,setup.account_decls_for(old,'2020-01-01'), queries=queries)
    monkeypatch.setattr(api_routes,'_root',lambda:root)
    app=Flask(__name__);api_ops.register(app,root,scripts_root=root);client=app.test_client()
    before=client.get('/api/setup').json
    paths={a['account_id']:a['accounts'] for a in before['assets']}
    selected=[{k:a[k] for k in ('channel','slot','tail','label','account_id') if k in a} for a in before['assets']]
    response=client.put('/api/setup',json=dict(assets=selected,create_accounts=True,opened_on='2020-01-01'))
    assert response.status_code==200
    after=client.get('/api/setup').json
    assert {a['account_id']:a['accounts'] for a in after['assets']}==paths
    assert not any(':Wallets:' in a for values in paths.values() for a in values)
    new_asset = dict(channel='boc', tail='8964', label='Salary', account_note='Monthly payroll')
    creation = dict(assets=[*selected, new_asset], create_accounts=True, opened_on='2020-01-01')
    response = client.put('/api/setup', json=creation)
    assert response.status_code == 200, response.json
    boc = next(a for a in response.json['assets'] if a['channel'] == 'boc')
    account = next(r for r in registry.load(root) if r['id'] == boc['account_id'])
    assert account['note'] == 'Monthly payroll'
    assert account['beancount_accounts'] == ['Assets:CN:BOC:8964']
    assert 'Monthly payroll' not in (root/'config/setup.yaml').read_text()
    saved_files = hashes(root)
    replay = client.put('/api/setup', json=creation)
    assert replay.status_code == 200, replay.json
    assert replay.json['assets'] == response.json['assets']
    assert replay.json['accounts']['mode'] == 'unchanged'
    assert replay.json['accounts']['created'] == []
    assert hashes(root) == saved_files

    submitted_boc = {k:v for k,v in boc.items() if k in ('channel','tail','label','account_id')}
    for creating, note in ((True, 'Bad write'), (False, 'Monthly payroll')):
        attempt = client.put('/api/setup', json=dict(assets=[*selected, {**submitted_boc, 'account_note': note}],
                                                     create_accounts=creating, opened_on='2020-01-01'))
        assert attempt.status_code == 400 and attempt.json['field'] == 'note'
    assert 'Bad write' not in (root/'config/setup.yaml').read_text()
    assert next(r for r in registry.load(root) if r['id'] == boc['account_id'])['note'] == 'Monthly payroll'
    assert client.put('/api/setup', json={'assets': selected}).status_code == 200
    retained = client.put('/api/setup', json=creation)
    assert retained.status_code == 400 and retained.json['field'] == 'note'
    assert next(r for r in registry.load(root) if r['id'] == boc['account_id'])['note'] == 'Monthly payroll'
    bad=[dict(x) for x in selected];bad[0]['account_id']=selected[1]['account_id']
    assert client.put('/api/setup',json=dict(assets=bad)).status_code==400


def test_rename_stop_delete_only_touch_one_zero_balance_instance(root):
    from core import account_delete
    (root/'main.bean').write_text('include "accounts.bean"\n',encoding='utf-8')
    first,_=wa.create(root,body(root,'alipay_cn',key='a',opened_on='2020-01-01'), queries=queries)
    second,_=wa.create(root,body(root,'alipay_cn',key='b',opened_on='2020-01-01'), queries=queries)
    aid,bid=first['asset']['account_id'],second['asset']['account_id']
    uploaded=uploads.save(root,'2026-10','alipay_cn','a.csv',b'only first wallet',account_id=aid)
    registry.rename(root,aid,'改名的钱包')
    assert next(x for x in uploads.state(root,'2026-10')['channels'] if x['account_id']==aid)['name']=='改名的钱包'
    from core.composition.booking_files import write_account_block

    from core.adapters.issuance_records import is_closed
    registry.close(root,aid,date.today().isoformat(),write_block=write_account_block,is_closed=is_closed)
    with pytest.raises(uploads.UploadError):
        uploads.save(root,'2026-10','alipay_cn','a.csv',b'new after close',account_id=aid)
    assert next(r for r in registry.generate(root) if r['id']==bid)['status']=='active'
    registry.reopen(root,aid,write_block=write_account_block)
    primary=first['asset']['accounts'][0]
    plan=account_delete.plan(root,primary, queries=queries)
    assert plan['can_delete']
    account_delete.execute(root,primary,plan['token'], queries=queries)
    assert [a['account_id'] for a in setup.valid_assets(root)]==[bid]
    current={r['id']:r for r in registry.generate(root)}
    assert current[aid]['status']=='deleted' and current[bid]['status']=='active'
    assert (root/'imports/2026-10'/uploaded['name']).read_bytes()==b'only first wallet'
    recreated,_=wa.create(root,body(root,'alipay_cn',key='c',opened_on='2020-01-01'), queries=queries)
    assert recreated['asset']['account_id'] not in (aid,bid)
