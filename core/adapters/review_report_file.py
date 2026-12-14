"""The saved channel diagnostics shown alongside one review queue."""
from pathlib import Path
import yaml

from core.contracts.source_formats import alipayhk_report_name


def alipayhk_report(root, month):
    path = Path(root) / alipayhk_report_name(month)
    if not path.is_file():
        return None
    report = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(report, dict) or report.get("month") != month:
        raise ValueError("AlipayHK 核对报告无效，请重新识别")
    return report


def wallet_report(root, month):
    path = Path(root) / "review" / f"{month}-enrich.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else None
