"""Helpers for synthetic local statements with explicit account selection."""
from scripts import close_month
from test_community_manual import post
from test_community_credit import CARD
from test_community_pipeline import MONTH, client_for


def setup_book(root, monkeypatch):
    from community_fixtures import enable_synthetic_institutions
    enable_synthetic_institutions(monkeypatch)
    client = client_for(root)
    with (root / 'accounts.bean').open('a', encoding='utf-8') as out:
        out.write(f'''2026-01-01 open {CARD} CNY
  cn_l1: "其他应付款"
  cn_l2: "Synthetic card"
  account_product: "credit_card"
''')
    monkeypatch.setattr(close_month, 'ROOT', root)
    rows = client.get('/api/setup?view=accounts').json['accounts']
    return client, {a: row['id'] for row in rows for a in row['beancount_accounts']}


def admit(client, account, mapping, data, identity=None):
    fields = dict(owner=account, data=data, currency='CNY', month=MONTH)
    result = post(client, 'local', mapping=mapping, identity=identity, **fields)
    assert result.status_code == 200 and result.json['can_save'], result.json
    preview = result.json
    assert not preview['statement_summary']['complete']
    saved = post(client, 'local', mapping=mapping, identity=identity, token=preview['preview_token'], **fields)
    assert saved.status_code == 201, saved.json
    assert saved.json['statement_summary'] == preview['statement_summary']
    # The external draft is no longer available. The book must be self-contained.
    next_preview = post(client, 'local', **fields)
    assert next_preview.status_code == 200, next_preview.json
    retry = post(client, 'local', token=next_preview.json['preview_token'], name='renamed.csv', **fields)
    assert retry.json['unchanged'] and retry.json['version'] == saved.json['version']
    return preview['preview_rows']
