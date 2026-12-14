"""Versions for parser and transform behavior, shared by recognition and version queries."""
from types import MappingProxyType


IMPORTER_VERSIONS = MappingProxyType({
    "alipay_cn": 8,  # Merchant categories cannot suppress fixed asset review.
    "wechat": 9,  # Preserve purchase review before merchant classification.
    # The new PDF reader and Flex translator require fresh evidence on open months.
    "boc": 5,
    "alipayhk": 5,
    "hsbc": 7,
    "n26": 2,  # Italian monthly EUR statements.
    "za": 8,
    "za_invest": 5,  # Retains statement event labels and explicit stock evidence for reviewed reward scopes.
    "wise": 7,  # Include bank-posted top-up evidence in the paired transfer review.
    "wise_funding_csv": 2,
    "ibkr": 6,
    "kraken": 5,
    "csv_local": 2,  # The per-book mapping digest is separately pinned in the input manifest.
    "demo_csv": 2,  # 解析器版本，口径变更即 +1（约定见 importers/__init__.py）
    "wechathk_shots": 4,
    "wallet_instances": 3,
    "alipayhk_reconcile": 5,  # Stable report order across diagnose and beangulp extraction.
    "enrich": 12,
    "month_window": 2,
    "wallet_history": 4,
    "wise_funding": 1,
    "investment_sources": 1,
    "dividend_tax": 1,
    "native_events": 1,
})


def snapshot():
    """Return an owned copy in CLI report order, without loading provider code."""
    from core.adapters import community_catalog
    dynamic = {key: community_catalog.version(key, row)
               for key, row in community_catalog.index().items()}
    return {**IMPORTER_VERSIONS, **dynamic}
