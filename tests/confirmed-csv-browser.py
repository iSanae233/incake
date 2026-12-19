"""Run the built UI against an isolated ledger and the unmodified local HTTP routes."""
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading

from flask import send_from_directory
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server


def exercise(root, ui, output):
    from test_community_pipeline import client_for, BANK, MONTH
    from test_community_credit import CARD, REPAY, PAYMENT, REFUND
    from test_csv_closing import FOOD, verify
    from test_pm111_reciprocal_transfers import confirm
    from core import community_statements
    from scripts import close_month

    client = client_for(root)
    app = client.application
    close_month.ROOT = root
    with (root / 'accounts.bean').open('a') as out:
        out.write(f'''2026-01-01 open {CARD} CNY
  cn_l1: "其他应付款"
  cn_l2: "Synthetic card"
  account_product: "credit_card"
''')
    (root / 'imports' / MONTH).mkdir(parents=True)

    @app.route('/app/<path:path>')
    def web(path):
        return send_from_directory(ui, 'index.html')

    @app.route('/static/app/<path:path>')
    def asset(path):
        return send_from_directory(ui, path)

    @app.route('/static/InterVariable.woff2')
    def font():
        return send_from_directory(ui.parent, 'InterVariable.woff2')

    assert not client.get('/api/statement-formats').json['formats']
    logging.getLogger('werkzeug').setLevel(logging.ERROR)
    with make_server('127.0.0.1', 0, app, threaded=True) as server, sync_playwright() as pw:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        host = f'http://127.0.0.1:{server.server_port}'
        browser = pw.chromium.launch(executable_path=os.environ['LEDGER_TEST_BROWSER'],
                                     args=['--disable-background-networking'])
        errors = []
        for lang, width in [('zh-CN', 1080), ('en', 390)]:
            en = lang == 'en'
            page = browser.new_page(viewport={'width': width, 'height': 850}, locale=lang, reduced_motion='reduce')
            page.set_default_timeout(18000)
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/*', lambda r: r.continue_() if r.request.url.startswith(host+'/') else r.abort())
            appearance = json.dumps({'locale':lang, 'theme':'light'})
            page.add_init_script(f"localStorage.setItem('ledger.appearance','{appearance}')")
            dialog = page.get_by_role('dialog')

            def button(zh, eng):
                return page.get_by_role('button', name=eng if en else zh, exact=True)

            def open_format(name):
                page.goto(host+'/app/setup', wait_until='networkidle', timeout=45000)
                button('账单格式', 'Statement formats').click()
                button('社区 CSV 格式', 'Community CSV formats').click()
                dialog.get_by_role('searchbox').fill(name)
                dialog.get_by_text(name, exact=True).click()

            def submit(name, label, raw):
                open_format(name)
                dialog.locator('[data-csv-example]').wait_for()
                with page.expect_file_chooser() as picker:
                    button('选择文件','Choose file').click()
                picker.value.set_files(dict(name='example.csv', mimeType='text/csv', buffer=raw))
                dialog.get_by_role('combobox', name='Target account' if en else '目标账户').click()
                page.get_by_role('option', name=label).click()
                assert button('账单月份', 'Statement month').inner_text() == MONTH
                with page.expect_response(lambda r: r.url.endswith('/import-preview')) as preview:
                    button('预览', 'Preview').click()
                save = button('确认导入', 'Confirm import')
                save.wait_for()
                if preview.value.json().get('format_conflicts'):
                    assert save.is_disabled()
                    dialog.locator('[data-format-conflicts]').get_by_role('checkbox').click()
                assert save.is_enabled()
                assert dialog.evaluate('d => d.scrollWidth <= d.clientWidth')
                page.screenshot(path=output/f'{lang}-confirm.png')
                with page.expect_response(lambda r: r.url.endswith('/import-confirm')) as reply:
                    save.click()
                assert reply.value.status == 201, reply.value.text()
                dialog.wait_for(state='hidden')
                page.wait_for_url(host+'/app/month/'+MONTH+'?step=1')
                page.wait_for_load_state('networkidle')
                page.locator('#up-files').wait_for()
                assert not button('导入 CSV', 'Import CSV').count()
                return reply.value.json()

            def reupload(label, raw):
                item = page.locator('[data-source-upload-owner]').filter(has_text=label)
                item.get_by_role('button', name='资料详情', exact=True).click()
                with page.expect_file_chooser() as picker:
                    item.get_by_role('button', name='替换', exact=True).click()
                picker.value.set_files(dict(name='same.csv', mimeType='text/csv', buffer=raw))
                with page.expect_response(lambda r: r.url.endswith('/uploads/' + MONTH)
                                          and r.request.method == 'POST') as reply:
                    item.get_by_role('button', name='确认替换', exact=True).click()
                assert reply.value.status == 201, reply.value.text()
                return reply.value.json()

            try:
                open_format('DE commerzbank csv-giro' if en else 'NO sparebank1 default')
                dialog.get_by_text('Preview only. Ambiguous account columns.' if en else '账号列有歧义，仅预览').wait_for()
                assert not button('确认导入','Confirm import').count()
                assert not dialog.get_by_role('combobox', name='Target account' if en else '目标账户').count()
                if en:
                    receipt = submit('SG HSBC Credit Card', 'Synthetic card',
                                     b'04/08/2026,Shop,-100.00\n09/08/2026,Refund,20.00\n24/08/2026,Payment,60.00\n')
                else:
                    raw = b'24/08/2026,Debit,-60.00,\n'
                    receipt = submit('SG HSBC Savings Account', '合成结算户', raw)
                    repeat = reupload('合成结算户', raw)
                    assert repeat['unchanged'] and receipt['version'] == repeat['version']
                assert receipt['account_id'] in community_statements.stored(root)
                page.reload(wait_until='networkidle', timeout=45000)
                state = client.get('/api/uploads/' + MONTH).json
                assert any(r.get('account_id') == receipt['account_id'] and r['uploaded'] for r in state['channels'])
                print(lang, 'saved and reopened', receipt['statement_summary']['transaction_count'], flush=True)
            except Exception:
                print(page.locator('body').inner_text()[-900:])
                page.screenshot(path=output/f'{lang}-failure.png')
                raise
            finally:
                page.close()
        browser.close()
        server.shutdown()
        assert not errors, errors
    close_month.stage_extract(MONTH)
    view = confirm(client, {'Shop':{'account':FOOD}, 'Refund':REFUND, 'Debit':REPAY, 'Payment':PAYMENT})
    assert view['Payment']['transfer_evidence']['state'] == 'paired'
    verify(root, client, [
        ('2026-08-04',[(CARD,-100),(FOOD,100)]),
        ('2026-08-09',[(CARD,20),(FOOD,-20)]),
        ('2026-08-24',[(BANK,-60),(CARD,60)]),
    ],40,20,80)
    print('Posting, duplicate protection, closing and replay passed.')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        os.environ['LEDGER_DATA_HOME'] = tmp + '/home'
        os.environ['LEDGER_ROOT'] = tmp + '/book'
        exercise(Path(tmp)/'book', Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
