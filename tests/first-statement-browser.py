"""Real HTTP and browser workflow, isolated synthetic data only."""
import logging
import os
from pathlib import Path
from hashlib import sha256
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from flask import send_from_directory
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server


def check(book, assets, output, scenario):
    from test_statement_registration import book as setup, SAMPLE, MULTI, KEY
    from core import community_statements
    client = setup(book)
    app = client.application
    app.static_folder = str(assets.parent)
    app.add_url_rule('/app/<path:route>', 'spa', lambda route: send_from_directory(assets, 'index.html'))
    app.add_url_rule('/static/app/<path:path>', 'ui', lambda path: send_from_directory(assets, path))
    app.add_url_rule('/static/InterVariable.woff2', 'font', lambda: send_from_directory(
        Path(__file__).resolve().parents[1] / 'scripts/webstatic', 'InterVariable.woff2'))
    logging.getLogger('werkzeug').setLevel(logging.ERROR)
    with make_server('127.0.0.1', 0, app, threaded=True) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        host = f'http://127.0.0.1:{server.server_port}'
        browser = pw.chromium.launch(executable_path=os.environ['LEDGER_TEST_BROWSER'],
                                     args=['--disable-background-networking','--use-mock-keychain'])
        sample = Path(__file__).with_name('fixtures') / 'hsbc_sample.pdf'
        locale, width, key, name, document, code, units = {
            'savings': ('zh-CN', 1280, 'sg-hsbc-savings', '旅行储蓄', SAMPLE, 'SGD', ['SGD']),
            'multi': ('en', 390, KEY, 'Daily funds', MULTI, None, ['EUR','USD']),
            'pdf': ('zh-CN', 960, 'native-hsbc', '港币及美元', sample.read_bytes(), None, ['HKD','USD']),
        }[scenario]
        en = locale == 'en'
        def t(cn,eng):
            return eng if en else cn
        page = browser.new_page(viewport={'width':width,'height':810},locale=locale)
        page.set_default_timeout(9000)
        page.route('**/*',lambda r:r.continue_() if r.request.url.startswith(host+'/') else r.abort())
        page.add_init_script(f"""localStorage.setItem('ledger.appearance',JSON.stringify({{locale:'{locale}',theme:'{'dark' if en else 'light'}'}}))""")
        errors = []
        page.on('pageerror',lambda err:errors.append(str(err)))
        def btn(cn,eng):
            return page.get_by_role('button',name=t(cn,eng),exact=True)
        def select(cn,eng,value):
            dialog.get_by_role('combobox',name=t(cn,eng),exact=True).click()
            page.get_by_role('option',name=value,exact=True).click()
        try:
            page.goto(host+'/app/setup',wait_until='networkidle')
            assert not btn('导入账单','Import statement').count()
            assert not btn('账单格式','Statement formats').count()
            btn('添加账户','Add account').first.click()
            dialog = page.locator('[data-slot=dialog-content][data-open]')
            search = dialog.get_by_role('searchbox')
            search.wait_for()
            if key.startswith('sg-'):
                search.fill('新加坡 汇丰')
                expect(dialog.locator('[data-bank]')).to_have_count(2)
                page.screenshot(path=output/'banks.png')
                dialog.locator('[data-bank="sg-hsbc-card"]').click()
                page.locator('input[type=file][accept*="csv"]').first.set_input_files(dict(name='wrong.pdf',mimeType='application/pdf',buffer=b'bad'))
                expect(dialog.get_by_role('alert')).to_be_visible()
                btn('返回银行列表','Back to banks').click()
                expect(search).to_have_value('')
            assert not dialog.locator('[data-bank="trial-firefly-676d752e2435"],[data-bank="trial-firefly-4ad4646276c5"]').count()
            dialog.locator(f'[data-bank="{key}"]').click()
            pdf = key.startswith('native-')
            dialog.locator('input[type=file]').set_input_files(dict(name='sample.'+('pdf' if pdf else 'csv'),
                mimeType='application/pdf' if pdf else 'text/csv',buffer=document))
            dialog.get_by_label(t('账户名称','Account name'),exact=True).fill(name)
            product=dialog.get_by_role('combobox',name=t('账户类型','Account type'))
            if product.count():
                select('账户类型','Account type',t('存款账户','Deposit account'))
            if code:
                select('币种','Currency',code)
            else:
                assert not dialog.get_by_role('combobox',name=t('币种','Currency')).count()
            if pdf:
                dialog.get_by_label('卡号后四位',exact=True).fill('1234')
            expect(dialog.locator('table')).to_be_visible(timeout=15000)
            for unit in units:
                expect(dialog).to_contain_text(unit)
            confirm = btn('添加账户并导入','Add account and import')
            if dialog.get_by_role('checkbox').count():
                assert confirm.is_disabled()
                dialog.get_by_role('checkbox').click()
            expect(confirm).to_be_enabled()
            assert dialog.evaluate('d=>d.scrollWidth<=d.clientWidth+1')
            page.screenshot(path=output/f'{key}-preview.png')
            with page.expect_response(lambda r:r.url.endswith('/registration-confirm')) as reply:
                confirm.click()
            assert reply.value.status==201,reply.value.text()
            saved=reply.value.json()
            assert sorted(saved['currencies'])==sorted(units)
            expect(dialog).not_to_be_visible()
            page.reload(wait_until='networkidle')
            expect(page.locator('[data-account-row]').filter(has_text=name).first).to_be_visible()
            if pdf:
                expect(page.locator('[data-account-row]').filter(has_text=name)).to_contain_text('汇丰香港 尾号 1234')
            page.screenshot(path=output/f'{key}-saved.png')
            row,=[a for a in client.get('/api/setup?view=accounts').json['accounts'] if a['id']==saved['account_id']]
            assert set(row['directory']['currencies'])>=set(units)
            if not pdf:
                assert saved['account_id'] in community_statements.stored(book)
            channel=client.get('/api/uploads/'+saved['month']).json['channels']
            assert any(c.get('account_id')==saved['account_id'] and c.get('uploaded') for c in channel)
            check_month(page, client, host, book, output, scenario, saved, document, t)
            assert not errors, errors
            print(key,units,'verified', flush=True)
        except Exception:
            print(page.locator('body').inner_text()[-550:],errors)
            page.screenshot(path=output/f'{key}-error.png')
            raise
        finally:
            page.close()
        browser.close()
        server.shutdown()


def check_month(page, client, host, book, output, scenario, saved, document, t):
    owner = saved['account_id']
    pdf = scenario == 'pdf'
    preview_path = '/registration-preview' if pdf else '/statement-preview'
    writes = []
    page.on('request', lambda req: writes.append(req.url) if req.method == 'POST'
            and req.url.endswith(('/registration-confirm', '/uploads/2026-08', '/uploads/2026-09')) else None)
    account_name = page.locator('[data-upload-name]').filter(has_text=saved['name'])
    item = page.locator('#up-files [data-source-upload-owner]').filter(has=account_name)
    target = item.locator('[data-upload-row]')
    preview = item.locator('[data-statement-preview]')
    action = lambda zh, en: item.get_by_role('button', name=t(zh, en), exact=True)
    accept = action('确认导入', 'Confirm import')
    replace = action('确认替换', 'Confirm replacement')

    def visit(month):
        page.goto(host+'/app/month/'+month+'?step=1', wait_until='networkidle')
        expect(target).to_have_count(1)
        if pdf:
            expect(target).to_contain_text('汇丰香港 尾号 1234')
        assert not page.get_by_role('button', name=t('导入 CSV','Import CSV'), exact=True).count()
        assert not item.get_by_role('searchbox').count()

    def current(month):
        rows = client.get('/api/uploads/'+month).json['channels']
        row, = [row for row in rows if row.get('account_id') == owner]
        return row['file']

    def read(raw, *, drag=False, replacing=False):
        before = len(writes)
        with page.expect_response(lambda r: r.url.endswith(preview_path), timeout=20000) as result:
            if drag:
                target.evaluate("""(e, text)=>{
                  const files=new DataTransfer()
                  files.items.add(new File([text],'september.csv',{type:'text/csv'}))
                  for (const event of ['dragover','drop'])
                    e.dispatchEvent(new DragEvent(event,{bubbles:true,cancelable:true,dataTransfer:files}))
                }""", raw.decode())
            else:
                with page.expect_file_chooser() as chooser:
                    if replacing:
                        action('更换文件','Change file').click()
                    else:
                        action('选择文件','Choose file').click()
                chooser.value.set_files(dict(name='updated.pdf' if pdf else 'updated.csv',
                                             mimeType='application/pdf' if pdf else 'text/csv', buffer=raw))
        expect(preview).to_be_visible()
        assert len(writes) == before
        return result.value

    def commit(month, raw, replacing=False):
        endpoint = '/registration-confirm' if pdf else '/uploads/'+month
        before = len(writes)
        with page.expect_response(lambda r: r.url.endswith(endpoint) and r.request.method=='POST', timeout=20000) as uploaded:
            (replace if replacing else accept).click()
        assert uploaded.value.status == 201, uploaded.value.text()
        receipt = uploaded.value.json()
        assert receipt['account_id'] == owner
        assert receipt['statement_summary']['file_sha256'] == sha256(raw).hexdigest()
        expect(preview).not_to_be_visible()
        expect(action('更换文件','Change file')).to_be_enabled()
        assert len(writes) == before + 1
        file = current(month)
        assert (book/'imports'/month/file['name']).read_bytes() == raw
        return file

    month = '2026-09'
    visit(month)
    assert not current(month)
    if pdf:
        # Use a different digest so rejection proves period validation, not duplicate detection.
        failed = read(document+b'\n')
        assert failed.status == 400 and failed.json()['field'] == 'month', failed.text()
        expect(preview.get_by_role('alert')).to_contain_text('月份')
        assert not action('重新预览','Preview again').count()
        assert not accept.count() and not replace.count() and not current(month) and not writes
        page.screenshot(path=output/'pdf-wrong-month.png', full_page=True)
        month = saved['month']
        visit(month)
        original = current(month)
        response = read(document, replacing=True)
        assert response.status == 409, response.text()
        expect(preview.get_by_role('alert')).to_contain_text('已接收')
        assert not action('重新预览','Preview again').count()
        revised = document+b'\n'
    else:
        september = document.replace(b'/08/', b'/09/').replace(b'-08-', b'-09-')
        response = read(september, drag=True)
        assert response.status == 200, response.text()
        expect(accept).to_be_enabled()
        if scenario == 'multi':
            rows = preview.locator('tbody tr')
            expect(rows).to_have_count(2)
            expect(rows.nth(0)).to_contain_text('EUR')
            expect(rows.nth(1)).to_contain_text('USD')
            expect(preview.locator('[data-statement-summary]')).to_contain_text('EUR')
            expect(preview.locator('[data-statement-summary]')).to_contain_text('USD')
            dates = preview.locator('[data-statement-summary] time')
            expect(dates).to_have_count(2)
            assert dates.evaluate_all('nodes=>nodes.every(node=>node.getClientRects().length===1)')
            summary = response.json()['statement_summary']
            assert summary['currency'] is None and 'inflow' not in summary and 'outflow' not in summary
            assert {r['currency']:(r['inflow'], r['outflow']) for r in summary['currency_totals']} == {
                'EUR': ('0', '7.00'), 'USD': ('3.25', '0')}
            assert preview.evaluate('p=>p.scrollWidth<=p.clientWidth+1')
        page.screenshot(path=output/('september.png' if scenario=='savings' else 'multi-september.png'), full_page=True)
        original = commit(month, september)
        if scenario=='savings':
            return
        response = read(september, replacing=True)
        assert response.status == 200, response.text()
        expect(preview).to_contain_text('already been received')
        revised = september + b'A;19-09-2026;X;A3;Lunch;-5.50;USD;EUR;;;\n'

    assert not accept.count() and not replace.count()
    assert current(month)['version'] == original['version']
    page.screenshot(path=output/f'{scenario}-duplicate.png', full_page=True)
    response = read(revised, replacing=True)
    assert response.status == 200, response.text()
    expect(replace).to_be_enabled()
    assert not accept.count()
    expect(preview).to_contain_text(original['name'])
    assert current(month)['version'] == original['version']
    if pdf:
        assert response.json()['replace_version'] == original['version']
        expect(preview.locator('tbody tr')).to_have_count(4)
    else:
        assert response.json()['previous_statement_summary']['file_sha256'] == sha256(september).hexdigest()
        expect(preview.locator('[data-statement-comparison] [data-statement-summary]')).to_have_count(2)
        expect(preview.locator('tbody tr')).to_have_count(3)
    page.screenshot(path=output/f'{scenario}-replacement.png', full_page=True)
    assert commit(month, revised, replacing=True)['version'] != original['version']
    assert len(writes) == (1 if pdf else 2)


if __name__=='__main__':
    output = Path(sys.argv[2]).resolve()
    output.mkdir(parents=True,exist_ok=True)
    for scenario in ('savings', 'multi', 'pdf'):
        with TemporaryDirectory() as tmp:
            os.environ.update(LEDGER_DATA_HOME=tmp+'/home',LEDGER_ROOT=tmp+'/book',LEDGER_MAIN_ROOT=tmp+'/book')
            check(Path(tmp)/'book',Path(sys.argv[1]).resolve(),output,scenario)
