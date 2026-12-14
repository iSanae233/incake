""
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from pathlib import Path

from importers.month_window import MonthWindow
from importers.source_reports import collector


@dataclass(frozen=True)
class ImportRun:
    root: Path
    month: str | None
    config: dict
    registry: tuple
    window: MonthWindow

    @property
    def importers(self):
        return [importer for _, importer, _ in self.registry]

    def ingest(self, *, report_paths, reports=None):
        from importers.ingestion import Ingest
        from core.application import extraction_versions as extract_versions
        from core.application.source_history import alipayhk_dependencies
        from core.composition.source_reads import files as source_reads
        from core.contracts import importer_versions
        from importers import alipayhk_reconcile, enrich, native_events

        registry = self.registry
        return Ingest(self.importers, hooks=[
            native_events.make_hook(registry, self.root, month=self.month,
                                    report_path=report_paths.get(native_events.REPORT_ENV), collect=collector(reports, "native")),
            alipayhk_reconcile.make_hook(self.config, registry, history_dependencies=partial(alipayhk_dependencies, source_reads=source_reads),
                                         root=self.root, month=self.month,
                                         report_path=report_paths.get(alipayhk_reconcile.REPORT_ENV), collect=collector(reports, "alipayhk")),
            enrich.make_hook(self.config, registry, root=self.root, month=self.month,
                             report_path=report_paths.get(enrich.REPORT_ENV), collect=collector(reports, "enrichment")),
            extract_versions.make_hook(registry, importer_versions.snapshot(),
                                       report_path=report_paths.get(extract_versions.REPORT_ENV), collect=collector(reports, "versions")),
        ])


def make_import_run(root, month, *, report_paths=None, reports=None, purpose="recognition",
                    selected_channel=None, wise_statement_paths=()):
    """One operation owns its configuration, instances and month-window counts."""
    from config.config import load_config
    from core.composition.credential_operations import source_pdf_passwords
    from core.composition.wise_imports import wise_reads
    from core.contracts.source_formats import window as period_window, wise_statement_period
    from importers import (alipay_cn, alipayhk, boc_wrapped, demo_csv, hsbc_pdf,
                           ibkr_wrapped, kraken, month_window, wallet_instances,
                           wechat_multi, wechathk_shots, wise, wise_funding_csv, za,
                           za_invest)

    root = Path(root).resolve()
    paths = report_paths or {}
    candidates = source_pdf_passwords(root, month, purpose=purpose) if selected_channel in (None, "boc") else ()
    config = load_config(root, month, pdf_passwords=candidates)
    config['_statement_month'] = month
    config["_wise_report_path"] = paths.get(wise_reads.originals.REPORT_ENV)
    if wise_statement_paths:
        originals = sorted(Path(name).absolute() for name in wise_statement_paths)
        if month:
            start, end = period_window(month)
            folder = (root / "imports" / month).resolve()
            for path in originals:
                if (path.is_symlink() or not path.is_file() or path.resolve().parent != folder
                        or wise_statement_period(path.name) != (start, end - timedelta(days=1))):
                    raise ValueError("invalid Wise statement input for selected month")
        config["_wise_statement_paths"] = [str(path.resolve()) for path in originals]
    window = month_window.MonthWindow(month, paths.get(month_window.REPORT_ENV))
    def wallet_config(cid, slot=None):
        from core.instance_config import card_accounts
        owner = config.get("legacy_owners", {}).get((cid, slot))
        targets = config.get("wallet_links", {}).get(owner)
        return config if targets is None else {**config, "card_accounts":
            card_accounts(root, allowed={target["account"] for target in targets})}

    # Identification and ambiguity diagnostics follow registry order.
    registry = [
        ("alipay_cn", alipay_cn.Importer(wallet_config("alipay_cn")), alipay_cn.VERSION),
        ("wechat", wechat_multi.Importer(wallet_config("wechat", "main"), "wechat-main", "Assets:CN:WeChat:Main"), wechat_multi.VERSION),
        ("wechat", wechat_multi.Importer(wallet_config("wechat", "alt"), "wechat-alt", "Assets:CN:WeChat:Alt"), wechat_multi.VERSION),
        ("boc", boc_wrapped.Importer(config), boc_wrapped.VERSION),
        ("alipayhk", alipayhk.Importer(config), alipayhk.VERSION),
        ("hsbc", hsbc_pdf.Importer(config), hsbc_pdf.VERSION),
        ("za", za.Importer(config), za.VERSION),
        ("za_invest", za_invest.Importer(config), za_invest.VERSION),
        ("wise", wise.Importer(config, reads=wise_reads, collect=collector(reports, "wise")), wise.VERSION),
        ("wise_funding_csv", wise_funding_csv.Importer(), wise_funding_csv.VERSION),
        ("ibkr", ibkr_wrapped.Importer(config, window=window), ibkr_wrapped.VERSION),
        ("kraken", kraken.Importer(config), kraken.VERSION),
        ("demo_csv", demo_csv.Importer(config), demo_csv.VERSION),
        ("wechathk_shots", wechathk_shots.Importer(), wechathk_shots.VERSION),
    ]
    if selected_channel is None or selected_channel.startswith("csv_"):
        from importers.community_csv import registered
        registry.extend(registered(root, month, config, selected_channel))
    if selected_channel in (None, "n26"):
        from core.n26_binding import get_binding
        from importers import n26_pdf
        binding = get_binding(root)
        if binding and (not month or month >= binding["start_month"]):
            registry.append(("n26", n26_pdf.Importer(config, binding, month), n26_pdf.VERSION))
    registry = wallet_instances.bind(registry, config, root, month=month)
    for channel, importer, _ in registry:
        # Only the native event hook may merge payments, using verified identity.
        importer.deduplicate = lambda entries, existing: None
        if channel in month_window.WINDOWED:
            window.wrap(importer)
    return ImportRun(root, month, config, tuple(registry), window)


def bill_entries(root, month):
    """内存重提取当月账单（仅文件渠道），返回 `(entries, notes)`。

    `entries`：`[(来源文件名, Transaction), ...]`。
    `notes`：供调用方原样打印的诊断文案（本函数**零打印**——渲染是消费者
    `scripts/reconcile.py` 的职责，两条诊断文案的措辞与原实现逐字节相同，
    只是从「直接 print」改成「攒进列表回传」）。

    跳过 `.yaml` 结尾的文件（API 渠道靠凭据文件激活，见
    `close_month.activate_api_sources` 的文档串），绝不触网——与
    reconcile.py 原行为同源。
    """
    root = Path(root)
    src = root / "imports" / month
    notes = []
    if not src.exists():
        notes.append(f"（无账单目录 {src}，跳过账单侧提取）")
        return [], notes
    from core.journal.core.data import Transaction
    from core.contracts.source_formats import API_FILES
    from importers.ingestion import candidates, statement_route

    importers = [importer for channel, importer, _ in make_import_run(root, month, purpose="diagnosis").registry
                 if channel not in API_FILES]
    out = []
    for f in sorted(src.iterdir()):
        if not f.is_file() or f.suffix.lower() == ".yaml":
            continue
        available = candidates(importers, f)
        if not available and statement_route(f):
            notes.append(f"（{f.name} 未找到对应的账单格式）")
        for imp in available:
            try:
                if not imp.identify(str(f)):
                    continue
                for e in imp.extract(str(f), []):
                    if isinstance(e, Transaction):
                        out.append((f.name, e))
            except Exception as exc:
                notes.append(f"（{f.name} 提取失败：{exc}）")
            break
    return out, notes
