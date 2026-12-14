"""Extracted statement evidence and API closing balances over an explicit ledger."""
import io
import os
from datetime import timedelta
from pathlib import Path

from core.journal import loader
from core.journal.core import data
from core.journal.core.amount import Amount
from core.journal.core.data import Balance, Price, Transaction
from core.journal.core.number import D
from core.journal.parser import parser, printer

from core import matching_rules as matching
from core.source_input_snapshot import format_extract_trailer
from core.contracts.errors import CloseError
from core.contracts.period import month_last_day
from core.domain.voucher_transaction import AUTO_TXN_RANK

from core.contracts.source_formats import (API_FILES, BALANCE_API_SNAPSHOT as SNAPSHOT_API,
                       BALANCE_BASIS_META as SNAPSHOT_META,
                       BALANCE_DERIVED as SNAPSHOT_DERIVED, BALANCE_WISE_STATEMENT)

API_SECRETS = tuple(API_FILES.values())

# 月末计量引擎自产分录的标签（见 core/engines/*.py）——推导断言要排除它们
ENGINE_TAGS = frozenset(AUTO_TXN_RANK)



def bean_check(root, path, *, debug):
    """账本最终闸门：**进程内**加载，errors 非空即 CloseError（P2b）。

    此前是 `subprocess.run([<venv>/bean-check.exe, main.bean])`。换掉的理由
    不是省一次进程启动，是「结账不该依赖解释器旁边恰好躺着一个 exe」：
    打包成桌面应用之后 `Path(sys.executable).with_name("bean-check.exe")`
    未必存在，而这一步失败的症状是「结账在最后一格无声地挂掉」。

    行为对齐 bean-check 本体：同一个 `core.journal.loader.load_file`，同一份
    `printer.print_errors` 文案，有错即非零退出（CloseError → exit 1）。
    打印行保留「bean-check」字样——使用手册与结账日志按它认这一步。
    """
    debug(f"·· bean-check {path}")
    _entries, errors, _options = loader.load_file(str(path))
    if errors:
        buf = io.StringIO()
        printer.print_errors(errors, file=buf)
        # 错误定位里的文件路径去掉数据根前缀（不把用户名目录印进日志）；
        # 相对路径照留——「哪个文件第几行」是修账要用的信息
        body = buf.getvalue().rstrip()
        for pre in {str(Path(root)), str(Path(root).resolve())}:
            body = body.replace(pre + os.sep, "").replace(pre + "/", "")
        raise CloseError("bean-check 未通过：\n" + body)


def parse_extracted(path):
    entries, errors, _ = parser.parse_file(str(path))
    hard = [er for er in errors if "syntax" in type(er).__name__.lower()]
    assert not hard, hard[:3]
    return [e for e in entries if isinstance(e, Transaction)]


def merged_extracted(root, month, extracted, want_folds=False, *, bind_published=True, say, policy_files, source_reads):
    """提取产物 → 入队/并账所用的交易列表（跨源同笔已按账本级政策合并）。

    **`stage_extract` 与 `stage_apply` 必须走同一份**：`queue.txn_ids()` 是
    按整批顺序发号的，两边看到的交易列表不一样，「第几笔」当场分岔，人工
    决定会静默错位（去塌陷 v2 那一课）。`core/queue_api.extracted_txns`
    读同一份文件时同样调 `matching.merge_extracted`，三处一份实现。

    合并本身零打印在 `core/matching.py` 里（`core/` 的约定），文案在这里打。
    """
    res = matching.merge_extracted(
        root,month,extracted,parse_extracted(extracted),bind_published=bind_published,
        mode=policy_files.matching_mode(root),source_reads=source_reads)
    for line in res["notes"]:
        say(line)
    return res if want_folds else res["txns"]


def extracted_balances(path):
    """extracted 中由 importer 自动生成的 balance 断言（银行结单期末余额）"""
    entries, _, _ = parser.parse_file(str(path))
    return [e for e in entries if isinstance(e, Balance)]


def statement_evidence(path):
    """Select the statement balances and prices from one parse of the adopted extraction."""
    entries, _, _ = parser.parse_file(str(path))
    return [e for e in entries if isinstance(e, Balance)], [e for e in entries if isinstance(e, Price)]


def extracted_prices(path):
    ""












    entries, _, _ = parser.parse_file(str(path))
    return [e for e in entries if isinstance(e, Price)]


def _source_of(sections, lineno):
    name = ""
    for start, src in sections:
        if start <= lineno:
            name = src
        else:
            break
    return name


def is_api_snapshot(entry, sections=()):
    """这条 balance 断言是不是「调用时刻读数」。

    优先使用来源明确声明的证据类型。旧产物没有标记时，按 API 来源分节识别。
    """
    meta = entry.meta or {}
    if meta.get(SNAPSHOT_META) == SNAPSHOT_API:
        return True
    if meta.get(SNAPSHOT_META) == BALANCE_WISE_STATEMENT:
        return False
    return _source_of(sections, meta.get("lineno") or 0) in API_SECRETS


def split_balances(bals, sections=()):
    """(结单期末断言, API 调用时刻断言)"""
    stmt = [b for b in bals if not is_api_snapshot(b, sections)]
    api = [b for b in bals if is_api_snapshot(b, sections)]
    return stmt, api


def _derive_scope(sections):
    ""




    seen = {src for _l, src in sections}
    from core.application import channel_catalogue
    return tuple(prefix for channel in channel_catalogue.api_channels()
                 if API_FILES.get(channel['id']) in seen
                 for prefix in channel.get("balance_prefixes", ()))


def load_for_month(root, purpose="推导期末断言", *, transaction=False, strict_balances=(),
                   month_reads, say, debug):
    """推导用的账本快照：容忍 Balance / Pad 类错误，其余一律拒绝。

    对调用方指定的已核实期间断言仍报错。容忍其余两类是因为此刻要写的
    推导断言还没落盘、被丢弃的
    API 快照断言也已不在。其余错误（语法、未开户、成本无解……）在一个
    要拿来算数的账本里就是硬伤——宁可停下，不许拿半坏的账本推导出一个
    看起来很像真的数。
    """
    if transaction:
        entries, errors = month_reads.uncommitted_ledger(root)
    else:
        entries, errors, _ = loader.load_file(str(root / "main.bean"))
    strict = {(b.date, b.account, b.amount.currency) for b in strict_balances}
    bad = [error for error in errors
           if not any(kind in type(error).__name__ for kind in ("Balance", "Pad"))
           or (strict and isinstance(error.entry, Balance)
               and (error.entry.date, error.entry.account, error.entry.amount.currency) in strict)]
    if bad:
        from core.ledger_validation import error_lines
        for detail, raw, src in error_lines(bad[:5], entries):
            say(f"！{detail}")
            debug(raw)
            if src.get("filename"):
                debug(f"{src.get('filename')}:{src.get('lineno')}")
        raise CloseError(f"账本有 {len(bad)} 处账务错误，{purpose}已中止；请先处理上述交易。")
    return entries


def derive_api_balances(month, sections, *, entries, verified=()):
    ""






    prefixes = _derive_scope(sections)
    if not prefixes:
        return []
    cutoff = month_last_day(month) + timedelta(days=1)
    m_start = date_of_month_start(month)
    verified_units = {(b.account, b.amount.currency) for b in verified if b.date == cutoff}

    inv = {}      # 账户 → {币种: 单位数}
    touched = {}
    for e in entries:
        if not isinstance(e, Transaction) or e.date >= cutoff:
            continue
        if set(e.tags or ()) & ENGINE_TAGS:





            continue
        for p in e.postings:
            if p.units is None or not any(p.account == name or p.account.startswith(name + ":")
                                          for name in prefixes):
                continue
            bucket = inv.setdefault(p.account, {})
            c = p.units.currency
            bucket[c] = bucket.get(c, D("0")) + p.units.number
            if e.date >= m_start:
                touched.setdefault(p.account, set()).add(c)

    out = []
    for acct in sorted(inv):
        for ccy in sorted(inv[acct]):
            if (acct, ccy) in verified_units:
                continue
            n = inv[acct][ccy]
            if n == 0 and ccy not in touched.get(acct, ()):
                continue



            n = D("0") if n == 0 else n
            meta = data.new_metadata("<derived>", 0,
                                     {SNAPSHOT_META: SNAPSHOT_DERIVED})
            out.append(Balance(meta, cutoff, acct,
                               Amount(n, ccy), None, None))
    return out


def date_of_month_start(month):
    from datetime import date as _date
    return _date(int(month[:4]), int(month[5:7]), 1)


def extract_digest(path, *, read_sections):
    """提取产物里**并账会消费的那部分**的内容摘要（F-78 ③ 的入账判据）。

    口径：分节头（哪份账单）+ 全部交易 + 结单期末断言 + 结单参考价，各按
    beancount 打印器的规范形态；**剔除 API 调用时刻断言**——它们并账时本来
    就丢弃（见 SNAPSHOT_API 一节），每次识别现取、读数不同，算进来会让
    「原样重跑一次识别」把入账标成过期。`stage_extract` 写进产物尾部的
    输入快照，`stage_apply` 盖进月文件的并账戳，月度状态机比这两个数。
    """
    import hashlib

    p = Path(path)
    entries, _errs, _ = parser.parse_file(str(p))
    sections = read_sections(p, legacy_posting_names=True)
    keep = [e for e in entries
            if isinstance(e, (Transaction, Price))
            or (isinstance(e, Balance) and not is_api_snapshot(e, sections))]
    text = ("\n".join(name for _l, name in sections) + "\n\n"
            + "\n".join(printer.format_entry(e) for e in keep))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def write_extract_trailer(extracted, snap, capabilities=None, *, read_sections, say, debug):
    """把输入快照 + 识别结果摘要追加到提取产物尾部（纯注释）。

    换行形态跟随产物本身（beangulp 在 Windows 上写 CRLF）——不顺手做
    规范化，留档要逐字节复制它。失败只打一行：快照缺失的产物按纪元前处理
    （`month_state.input_changes` 退回序号时钟），不是提取失败。
    """
    try:
        p = Path(extracted)
        raw = p.read_bytes()
        nl = "\r\n" if b"\r\n" in raw else "\n"
        trailer = format_extract_trailer(snap, extract_digest(p, read_sections=read_sections))
        if capabilities is not None:
            from core.application import extraction_versions as extract_versions
            trailer += extract_versions.format_manifest(capabilities)
        if raw and not raw.endswith(b"\n"):
            trailer = "\n" + trailer
        with open(p, "ab") as f:
            f.write(trailer.replace("\n", nl).encode("utf-8"))
    except Exception as exc:                      # noqa: BLE001 见文档串
        if capabilities is not None:
            raise CloseError("识别版本依据未能保存，请重新识别后再入账") from exc
        say("！本次识别的输入快照没有写上（不影响识别，账单变动提示可能不准）")
        debug(f"提取输入快照写入失败：{exc}")


def require_current_extraction(root, month):
    from core.application import extraction_versions as extract_versions
    try:
        extract_versions.require_current(root, month)
    except extract_versions.OutdatedExtraction as exc:
        raise CloseError(str(exc)) from exc


def require_source_stage(root, month, stage, *, queries):
    from core import source_admission
    from core.contracts.errors import CorrectionError
    try:
        source_admission.require_stage(root, month, stage, queries=queries)
    except CorrectionError as exc:
        raise CloseError(exc.detail) from exc
