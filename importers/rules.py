"""分类与耐用品资本化的共享逻辑。"""

import sys
from pathlib import Path

from core.journal.core import data
from china_bean_importers.common import match_destination_and_metadata

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.adapters import import_policy_files, import_rule_files  # noqa: E402
from core.domain import accounting_policy, merchant_rules  # noqa: E402

def classify(config, narration, payee, default, month=None, *, direction=None, txn=None):
    ""






    direction = merchant_rules.transaction_direction(txn) if direction is None else direction
    default = merchant_rules.directional_uncategorized(default, direction)
    if month is not None:
        root = config.get("_ledger_root")
        if "_rules" in config:
            rules = merchant_rules.active_rules(config["_rules"], month)
        else:
            rules = import_rule_files.rules_for(root, month)
        return merchant_rules.match_detail(narration or "", payee or "", rules, direction=direction)["account"] or default
    cfg = {**config, "detail_mappings": [m for m in config.get("detail_mappings", [])
            if merchant_rules.direction_allows({"account": m.destination_account}, direction)]}
    account, _meta, _tags = match_destination_and_metadata(
        cfg, narration or "", payee or ""
    )
    return account or default


def without_category_rules(config):
    """Vendor's matcher has no amount; apply category rules after parsing cash."""
    return {**config, "detail_mappings": [m for m in config.get("detail_mappings", [])
            if not str(m.destination_account or "").startswith(("Expenses:", "Income:"))]}


def classify_entries(config, entries, *, all_categories=False, exclude=()):
    out = []
    for entry in entries:
        if not isinstance(entry, data.Transaction) or len(entry.postings) != 2:
            out.append(entry)
            continue
        postings = []
        for posting in entry.postings:
            if ((posting.account in ("Expenses:Uncategorized", "Income:Uncategorized")
                 or all_categories and posting.account.startswith(("Expenses:", "Income:")))
                    and posting.account not in exclude
                    and all(p.cost is None and p.price is None for p in entry.postings)):
                target = classify(config, entry.narration, entry.payee, posting.account,
                                  month=entry.date.strftime("%Y-%m"),
                                  direction=merchant_rules.transaction_direction(entry))
                posting = posting._replace(account=target)
            postings.append(posting)
        out.append(entry._replace(postings=postings))
    return out


def classify_wallet_entries(config, entries, **options):
    """A merchant can suggest an eligible expense but cannot suppress a purchase review."""
    return capitalize_durables(entries, config=config, classify_options=options)


def capitalize_durables(entries, *, config=None, classify_options=None):
    """国内钱包消费的耐用品识别：购物类支出 ≥ 阈值 → 资本化 + 打标签复核。
    仅用于支付宝/微信包装（HK 侧渠道不适用，避免误伤退款对）。
    政策为 expense 时整条通道关闭——一律计入当期费用，不建台账不折旧。"""
    config = config or {}
    root = config.get("_ledger_root")
    current = config.get("_policy")
    if current is None:
        current = import_policy_files.document(root)
    changes = config.get("_policy_changes")
    sources = accounting_policy.capitalize_sources(current)
    cost_account = accounting_policy.cost_account(current)
    capitalization = {}
    out = []
    for e in entries:
        eligible = False
        if (isinstance(e, data.Transaction) and len(e.postings) == 2
                and e.postings[0].units is not None and e.postings[0].units.number < 0
                and e.postings[1].account.startswith("Expenses:")
                and not {"transfer", "refund", "reversal"}.intersection(e.tags or ())):
            units = e.postings[0].units
            month = e.date.strftime("%Y-%m")
            if month not in capitalization:
                if changes is None:
                    changes = import_policy_files.amendments(root)
                effective = accounting_policy.effective(month, current, changes)
                capitalization[month] = (accounting_policy.capitalize_min(effective)
                                         if accounting_policy.treatment(effective) == "capitalize" else {})
            threshold = capitalization[month].get(units.currency)
            eligible = threshold is not None and units.number <= -threshold
        # An eligible raw purchase never passes through the merchant classifier.
        # For other rows retain the existing ability to identify shopping by rule.
        if classify_options is not None and not (eligible and e.postings[1].account in sources):
            e, = classify_entries(config, [e], **classify_options)
        if eligible and e.postings[1].account in sources:
            e = e._replace(
                tags=(e.tags or frozenset()) | {"durable", "confirmation-needed"},
                postings=[e.postings[0], e.postings[1]._replace(account=cost_account)],
            )
        out.append(e)
    return out
