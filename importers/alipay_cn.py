"""国内支付宝包装：跨币种镜像丢弃 + 耐用品资本化。"""

from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["alipay_cn"]

from china_bean_importers.beangulp.alipay_mobile import Importer as AlipayImporter

from importers.mirror import drop_hk_card_entries
from importers.rules import classify_wallet_entries, without_category_rules


class Importer(AlipayImporter):
    def __init__(self,config):
        self._classification_config = config
        super().__init__(without_category_rules(config))
        self.wallet_evidence_by_file={}

    def wallet_evidence_for(self,filepath):
        from pathlib import Path
        return self.wallet_evidence_by_file.get(str(Path(filepath).resolve()),())

    def extract(self, filepath: str, existing=None):
        from pathlib import Path
        from importers.alipay_order_evidence import read
        self.wallet_evidence_by_file[str(Path(filepath).resolve())]=read(filepath,self.config)
        source = self.config["importers"]["alipay"]
        from importers.native_events import annotate
        entries = classify_wallet_entries(
            self._classification_config, drop_hk_card_entries(super().extract(filepath, existing), self.config),
            all_categories=True,
            exclude=tuple(source[key] for key in ("red_packet_income_account", "red_packet_expense_account")
                          if source.get(key)))
        return annotate(entries, 'alipay_cn', source.get('account') or 'alipay-cn-legacy')
