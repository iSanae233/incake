"""Keep BOC cash facts; evidence-based mirror selection runs after all files."""
from pathlib import Path

from china_bean_importers.beangulp.boc_debit_card import Importer as VendorImporter
from importers.rules import classify_entries, without_category_rules

from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["boc"]


class Importer(VendorImporter):
    def __init__(self,config):
        cfg=dict(config)
        cfg["importers"]=dict(config["importers"])
        cfg["importers"]["card_narration_blacklist"]=[]
        self._classification_config = cfg
        super().__init__(without_category_rules(cfg))

    def identify(self, filepath):
        return Path(filepath).suffix.lower() == ".pdf" and super().identify(filepath)

    def extract(self, filepath, existing=None):
        from core.statement_ownership import statement_account
        expected = statement_account(self._classification_config, "boc", filepath, None)
        rows = super().extract(filepath, existing)
        if not rows:
            raise ValueError("未识别到有效结单记录，请核对原件的表格版式")
        if expected and any((e.postings[0].account != expected if getattr(e, 'postings', None)
                             else getattr(e, 'account', expected) != expected) for e in rows):
            raise ValueError("账单卡号和所选账户不一致，请核对付款账户")
        from importers.bank_transfers import wise_transfer
        result = classify_entries(self._classification_config, rows)
        return [e._replace(meta={**(e.meta or {}), "transfer_recipient": "wise"})
                if getattr(e, "postings", None) and e.postings[0].units and e.postings[0].units.number < 0
                and wise_transfer(e.narration or "") else e for e in result]
