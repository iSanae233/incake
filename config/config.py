"""Vendor and native importer configuration for one explicit ledger run."""

from copy import deepcopy
from core.domain.account_vocabulary import LEGACY_HUABEI_ACCOUNT, LEGACY_LINGQIANTONG_ACCOUNT, LEGACY_MONTHLY_PAYMENT_ACCOUNT
from core.domain.merchant_rules import active_rules
from pathlib import Path

from china_bean_importers.common import SAME_AS_NARRATION
from china_bean_importers.common import BillDetailMapping as BDM

from core.adapters.read_storage import FileReadStorage, file_ref
def _bdm(keywords, account, priority=0):
    """narration 与 payee 用同一组关键词做 OR 匹配；priority 大者胜出"""
    return BDM(
        narration_keywords=[str(k) for k in keywords],
        payee_keywords=SAME_AS_NARRATION,
        destination_account=account,
        priority=priority,
    )


# Ledger-owned instances and passwords are supplied only by load_config.
_BASE = {




    "card_accounts": {},

    # 加密 PDF 密码（中行流水）——凭据纪律：只允许存在于 config/secrets/
    "pdf_passwords": [],

    # 无法归类的收支落未分类
    "unknown_expense_account": "Expenses:Uncategorized",
    "unknown_income_account": "Income:Uncategorized",

    # 商户→科目关键词规则（narration/payee OR 匹配；退款同商户自动成负费用）
    # 规则本体在 config/rules.yaml，审核队列 apply 阶段可自动追加
    "detail_mappings": [],

    "importers": {
        # 保留 vendor 配置形状，不凭支付机构名称过滤银行流水。
        "card_narration_whitelist": [],
        "card_narration_blacklist": [],

        "alipay": {
            "account": "Assets:CN:Alipay",
            "yuebao_account": "Assets:CN:Alipay:Yuebao",
            "huabei_account": LEGACY_HUABEI_ACCOUNT,
            "douyin_monthly_payment_account": LEGACY_MONTHLY_PAYMENT_ACCOUNT,
            "red_packet_income_account": "Income:CN:RedPacket",
            "red_packet_expense_account": "Expenses:Social:RedPacket",
            # 支付宝账单自带分类兜底（关键词规则优先，见 alipay_mobile 源码顺序）
            "category_mapping": {
                "餐饮美食": "Expenses:Food",
                "交通出行": "Expenses:Transport",
                "日用百货": "Expenses:Shopping",
                "数码电器": "Expenses:Shopping",
                "家居家装": "Expenses:Shopping",
                "服饰装扮": "Expenses:Shopping",
                "文化休闲": "Expenses:Entertainment",
                "充值缴费": "Expenses:Utilities",
                "公共服务": "Expenses:Utilities",
                "医疗健康": "Expenses:Medical",
            },
        },

        "wechat": {
            # account 由 importers/wechat_multi.py 按文件名 token 覆盖
            "account": "Assets:CN:WeChat:Main",
            "lingqiantong_account": LEGACY_LINGQIANTONG_ACCOUNT,
            "red_packet_income_account": "Income:CN:RedPacket",
            "red_packet_expense_account": "Expenses:Social:RedPacket",
            "family_card_expense_account": "Expenses:Social:FamilyCard",
            "group_payment_expense_account": "Expenses:Social:GroupPayment",
            "group_payment_income_account": "Income:CN:GroupPayment",
            "transfer_expense_account": "Expenses:TransfersOut",
            "transfer_income_account": "Income:TransfersIn",
        },

        # AlipayHK 交易記錄證明 PDF（自写 importer）
        # 先保留钱包和银行各自的流水；同一事件由双方凭证核对。
        "alipayhk": {
            "funding_account": None,
        },

        # 汇丰 One 月结单 PDF（自写 importer）
        # 跨币种绑卡消费（微信 CNY → 汇丰扣 HKD）以本结单为准；
        # 保留转入流水，核对转出凭证后再合并。
        # account（实例层）：setup 里唯一的汇丰实例的科目
        "hsbc_pdf": {
            "account": None,
        },

        # Wise（activities API，个人 token 免 SCA；结单端点已被 Wise 停用）
        "wise": {
            "account": "Assets:HK:Wise",

            "topup_account": None,
        },

        # Kraken 交易所 API（kraken.yaml 复制进当月目录激活；只读权限即可）
        "kraken": {
            "account": "Assets:Intangible:Kraken",
        },

        # 众安 ZA Bank 综合月结单 PDF（自写 importer）
        "za": {
            # 实例层：setup 里唯一的众安实例的科目
            "account": None,

            "own_transfer_map": {},
        },

        # 众安 ZA Bank **投资账户**月结单 PDF（自写 importer）——与上面的 za
        # 是两个账户：银行单进 Assets:HK:ZA:*，投资单进 Assets:Invest:ZA:*。
        # 这里只有科目根，没有任何实例信息（账号/持仓标的都从结单内容取）。
        "za_invest": {
            "account": "Assets:Invest:ZA",          # 持仓科目前缀
            "cash_account": "Assets:Invest:ZA:Cash",  # 交收清算（结单无现金段）
            "income_account": "Income:Invest:ZA",     # 现金股息（按入账净额）
            "fee_account": "Expenses:Invest:Fees",    # 佣金 + 平台费
        },
    },
}


def load_config(root, month, *, pdf_passwords=None):
    """Read the rule and instance facts for this run, after root selection."""
    from config import rules
    from core.adapters.policy_documents import FilePolicyInputs
    from core.contracts import request_memo
    from core.contracts.storage_values import ReadChangedError
    from core.read_context import validate_observations
    from core import instance_config
    from core.composition.wallet_imports import wallet_reads

    root = Path(root).resolve()
    cfg = deepcopy(_BASE)
    cfg["_ledger_root"] = root
    cfg["_wallet_reads"] = wallet_reads
    rules_path = rules.rules_path(root)
    storage = FileReadStorage()
    rules_ref = file_ref(rules_path, root=root)
    try:
        with request_memo.capture() as observed:
            try:
                storage.read_blob(rules_ref)
            except FileNotFoundError:
                pass
            cfg["_policy"], cfg["_policy_changes"] = FilePolicyInputs().source_pair(root)
            cfg["_rules"] = deepcopy(rules.load_rules(path=rules_path, fresh=True))
        validate_observations("recognition-policy-and-rules", observed)
    except ReadChangedError as error:
        raise ValueError("识别期间政策或规则配置已有变动，请重试。") from error
    selected = active_rules(cfg["_rules"], month)
    # The vendor compares misses as priority zero. Shift the whole scale together.
    offset = -min(0, min((row["priority"] for row in selected), default=0))
    cfg["detail_mappings"] = [_bdm(row["keywords"], row["account"], row["priority"] + offset)
                              for row in selected]
    if pdf_passwords is None:
        from core.composition.credential_operations import source_pdf_passwords

        pdf_passwords = source_pdf_passwords(root, month, purpose="recognition")
    cfg["pdf_passwords"] = list(pdf_passwords)
    cfg = instance_config.apply(cfg, root)
    # Keep duplicates so a legacy selection with shared settlement accounts fails closed.
    cfg["importers"]["za_invest"]["tails"] = tuple(
        str(row.get("tail") or "").strip() for row in instance_config.setup_assets(root)
        if row.get("channel") == "za_invest"
    )
    return cfg


