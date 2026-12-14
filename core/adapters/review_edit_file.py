"""Fresh review observations while the review editor owns its write scope."""
import os
import shutil

import yaml

from core.adapters.review_queue_file import write_queue
from core.contracts.period import MONTH
from core.contracts.operation_paths import queue_path
from core.contracts.month_files import enrich_report_path, matching_report_path
from core.contracts.source_formats import alipayhk_report_name


def _require_queue(path):
    if path.parent.name != "review" or path.suffix != ".yaml" or not MONTH.fullmatch(path.stem):
        raise ValueError("Review edits require a monthly review document")
    return path


class FileReviewEdits:
    """Read the exact editable document and replace it through the existing writer."""

    def __init__(self, *, write_scope, policy_files):
        self.write_scope = write_scope
        self.policy_files = policy_files

    @staticmethod
    def exists(path):
        return path.exists()

    @staticmethod
    def read_fresh(path, *, with_revision=False):
        from core.adapters.read_storage import FileReadStorage, file_ref
        decoded = FileReadStorage().read_yaml(file_ref(_require_queue(path)))
        document = decoded.value or {}
        if with_revision:
            observed = next(dep.revision for dep in decoded.proof.dependencies if dep.kind == "blob")
            return document, observed.content_revision.removeprefix("sha256:")[:16]
        return document

    @staticmethod
    def write(path, document, *, writer=None):
        write_queue(_require_queue(path), document, writer=writer)


    @staticmethod
    def stage_queue(root, month, document):
        path = _require_queue(queue_path(root, month))
        path.parent.mkdir(exist_ok=True)
        path.write_text(yaml.safe_dump(document, allow_unicode=True, sort_keys=False, width=100),
                        encoding="utf-8")

    @staticmethod
    def matching_report(root, month):
        from core.adapters.read_storage import safe_yaml_text
        path = matching_report_path(root, month)
        return (safe_yaml_text(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}

    @staticmethod
    def write_matching(root, month, report):
        return _replace_report(matching_report_path(root, month), report, width=100)

    @staticmethod
    def write_enrichment(root, month, report):
        return _replace_report(enrich_report_path(root, month), report, width=100)

    @staticmethod
    def write_alipayhk(root, month, report):
        return _replace_report(root / alipayhk_report_name(month), report)


    def archive(self, root, month, *, debug):
        """审核队列（与 P3 跨源体检报告）随结账归档进 reports/<月>/，作人工
        决定/自动诊断的审计痕迹。

        此前各处文档声称队列「入 git」，实际从未被提交（P0 修正）——审计
        痕迹跟着交付件走，每次重结账刷新一份。没有队列文件（纯手工月）跳过
        队列这一份；跨源体检文件独立判存在，两者互不阻挡对方归档。
        """
        dst = None
        qp = queue_path(root, month)
        if qp.exists():
            rd = root / "reports" / month
            rd.mkdir(parents=True, exist_ok=True)
            dst = rd / f"review-{month}.yaml"
            shutil.copyfile(qp, dst)
            debug(f"·· 审核队列归档 → reports/{month}/{dst.name}")

        mp = matching_report_path(root, month)
        if mp.exists():
            rd = root / "reports" / month
            rd.mkdir(parents=True, exist_ok=True)
            mdst = rd / f"matching-{month}.yaml"
            shutil.copyfile(mp, mdst)
            debug(f"·· 跨源体检归档 → reports/{month}/{mdst.name}")

        # 辅助单据贴合报告：同族，有才拷（随 reports/<月>/ 进结账归档 outputs/）
        ep = enrich_report_path(root, month)
        if ep.exists():
            rd = root / "reports" / month
            rd.mkdir(parents=True, exist_ok=True)
            edst = rd / f"enrich-{month}.yaml"
            shutil.copyfile(ep, edst)
            debug(f"·· 辅助单据贴合报告归档 → reports/{month}/{edst.name}")

        source = root / alipayhk_report_name(month)
        target = root / "reports" / month / f"alipayhk-{month}.yaml"
        if source.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        else:
            target.unlink(missing_ok=True)

        return dst


def _replace_report(path, report, **yaml_options):
    if report is None:
        path.unlink(missing_ok=True)
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(path.name + ".part")
    pending.write_text(yaml.safe_dump(report, allow_unicode=True, sort_keys=False, **yaml_options),
                       encoding="utf-8", newline="\n")
    os.replace(pending, path)
    return path
