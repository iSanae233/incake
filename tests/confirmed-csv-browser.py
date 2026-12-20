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

            # Existing-account admission remains covered through the pinned API.
            # New-account UI, read-only exclusions and next-month drop run in first-statement-browser.py.
            def submit(name, label, raw):
                from test_confirmed_csv import admit
                page.goto(host+'/app/setup', wait_until='networkidle', timeout=45000)
                assert not button('账单格式', 'Statement formats').count()
                button('添加账户', 'Add account').first.click()
                dialog.get_by_role('searchbox').wait_for()
                assert not dialog.locator('[data-bank="trial-firefly-676d752e2435"],[data-bank="trial-firefly-4ad4646276c5"]').count()
                assert not button('确认导入','Confirm import').count()
                page.keyboard.press('Escape')
                is_card = name.endswith('Credit Card')
                account, = [a for a in client.get('/api/setup?view=accounts').json['accounts']
                            if a['beancount_accounts']==[CARD if is_card else BANK]]
                assert account['name']==label
                receipt = admit(client,account['id'],raw,key='sg-hsbc-card' if is_card else 'sg-hsbc-savings',
                                product='credit_card' if is_card else 'deposit')
                page.goto(host+'/app/month/'+MONTH+'?step=1',wait_until='networkidle')
                page.locator('#up-files').wait_for()
                assert not button('导入 CSV', 'Import CSV').count()
                page.screenshot(path=output/f'{lang}-confirmed.png')
                return receipt

            def reupload(label, raw):
                item = page.locator('[data-source-upload-owner]').filter(has_text=label)
                with page.expect_file_chooser() as picker:
                    item.get_by_role('button', name='更换文件', exact=True).click()
                picker.value.set_files(dict(name='same.csv', mimeType='text/csv', buffer=raw))
                item.get_by_text('本月已接收过这份账单。',exact=True).wait_for()
                assert not item.get_by_role('button',name='确认替换',exact=True).count()
                latest=client.get('/api/uploads/'+MONTH).json
                row,=[c for c in latest['channels'] if c.get('account_id')==receipt['account_id']]
                assert row['statement_summary']==receipt['statement_summary']
                return row['file']['version']

            try:
                if en:
                    receipt = submit('SG HSBC Credit Card', 'Synthetic card',
                                     b'04/08/2026,Shop,-100.00\n09/08/2026,Refund,20.00\n24/08/2026,Payment,60.00\n')
                else:
                    raw = b'24/08/2026,Debit,-60.00,\n'
                    receipt = submit('SG HSBC Savings Account', '合成结算户', raw)
                    repeat = reupload('合成结算户', raw)
                    assert receipt['version'] == repeat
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
