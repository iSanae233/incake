"""微信账单包装：
1. 按文件名 token（如 wechat-main / wechat-alt）区分两个微信号，
   不依赖账单里的昵称等个人信息
2. 港币卡（汇丰/众安）的绑卡消费属跨币种交易，以银行结单为准，钱包侧丢弃
"""

from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["wechat"]

from pathlib import Path
import csv
import os

from china_bean_importers.beangulp.wechat import Importer as WeChatImporter

from importers.mirror import drop_hk_card_entries, statement_cash
from importers.rules import classify_wallet_entries, without_category_rules
from importers.wallet_evidence import from_transaction


class Importer(WeChatImporter):
    def __init__(self, config, filename_token: str, balance_account: str) -> None:
        # 只浅拷贝需覆盖的层级；不能 deepcopy 整个 config——
        # detail_mappings 里的 SAME_AS_NARRATION 哨兵对象会被拷贝而失去同一性
        cfg = dict(config)
        cfg["importers"] = dict(config["importers"])
        cfg["importers"]["wechat"] = dict(config["importers"]["wechat"])
        cfg["importers"]["wechat"]["account"] = balance_account
        self._classification_config = cfg
        super().__init__(without_category_rules(cfg))
        self.filename_token = filename_token.lower()
        self.balance_account = balance_account
        self.wallet_evidence_by_file = {}

    @staticmethod
    def _evidence_key(filepath):
        return os.path.normcase(os.path.abspath(os.fspath(filepath)))

    def wallet_evidence_for(self, filepath):
        """Return the immutable evidence snapshot belonging to this file."""
        return self.wallet_evidence_by_file.get(self._evidence_key(filepath), ())

    def identify(self, filepath: str) -> bool:
        if self.filename_token not in Path(filepath).name.lower():
            return False
        return bool(super().identify(filepath))

    def _csv_source_lines(self):
        # The upstream reader omits blank lines and counts parsed CSV records.
        # Keep its exact selection while mapping each record back to the file.
        original = [i for i, line in enumerate(self.full_content.splitlines(), 1) if line.strip()]
        reader = csv.reader(self.content)
        offsets = []
        start = 0
        for _ in reader:
            offsets.append(original[start])
            start = reader.line_num
        return offsets

    def extract(self, filepath: str, existing=None):
        # One importer instance can extract several files; replace only this
        # filepath's prior snapshot so earlier files remain independently usable.
        key = self._evidence_key(filepath)
        self.wallet_evidence_by_file.pop(key, None)
        raw_entries = super().extract(filepath, existing)
        source = Path(filepath).name
        is_xlsx = Path(filepath).suffix.lower() == ".xlsx"
        csv_lines = [] if is_xlsx else self._csv_source_lines()
        bank_accounts={f"{prefix}:{bank}:{tail}"
                       for prefix,banks in self.config.get("card_accounts",{}).items()
                       for bank,tails in banks.items() for tail in tails}
        evidence = []
        for entry in raw_entries:
            if (getattr(entry, "postings", None)
                    and (entry.postings[0].account in bank_accounts
                         or not bank_accounts and statement_cash(self.config, entry.postings[0].account))):
                try:
                    offset = (entry.meta or {}).get("lineno")
                    # Workbook conversion emits one CSV record per sheet row.
                    line = None
                    if isinstance(offset, int) and offset >= 0:
                        line = offset + 1 if is_xlsx else (
                            csv_lines[offset] if offset < len(csv_lines) else None)
                    evidence.append(from_transaction(
                        entry, source, self.balance_account, source_line=line))
                except ValueError:
                    # Unsafe or multi-funding rows remain excluded from cash and
                    # are not promoted to description evidence.
                    continue
        self.wallet_evidence_by_file[key] = tuple(evidence)
        from importers.native_events import annotate
        entries = classify_wallet_entries(self._classification_config, drop_hk_card_entries(raw_entries, self.config))
        return annotate(entries, 'wechat', self.balance_account)
