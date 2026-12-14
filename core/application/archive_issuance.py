"""Admission, accounting rendering and verification of an immutable issued edition."""
from core.domain.accounting_policy import CurrencyScope, base_of
from base64 import urlsafe_b64decode
from datetime import date
import json
from pathlib import Path
import re

from core import balance_verification, notes, periods
from core.contracts.archive_paths import ArchiveError, statement_bytes
from core.contracts.query_scope import IssuedVoucherScope


def snapshot(root, month, today=None, *, edition_store, read_queue, materialize, now, find_archive, calendar, require_write):
    root = Path(root)
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", str(month)):
        raise ArchiveError(f"月份格式应为 YYYY-MM: {month}")
    periods.require_ended(root,month)
    with edition_store.lock(root) as root:
        balance_verification.require_confirmed(
            root,month,read_queue(root,month),find_archive=find_archive,phase=calendar(month))
        require_write(root)
        edition = edition_store.publish(root,month,today or date.today(),workspace_id=edition_store.workspace_key(root),
                                       materialize=materialize,now=now)
        return edition


def statements(root, month, today, *, entries, version, allow_empty, ccys, technical_equity,
               note_files, entry_files, notes_version, issued_scope=None, issued_currencies=None,
               counterparty_presentation=None, cashflow_presentation=None):
    """Render archive and replay from the same already bound accounting inputs."""
    from core.statement_payloads import NoMonth, statements_payload

    def notes_of(month):
        return notes.build(root, month, entries=entries, files=note_files, version=notes_version)

    try:
        # eq_tech 同 ccys：按 root 现读（坑 47 的归档重放半边）——归档
        # inputs/ 里的政策才是当时的知识水位
        # 序时账行的身份（B2①）同样按 root 现算：归档 inputs/ 里有
        # 实际 include 文件与已识别来源（`input_files` 的名单），
        # 所以重放能算出**同一批 id**——那也正是「输入名单是否完整」
        # 的又一道对拎（少拷一个月文件，那个月的账单行 id 会整批变 null）
        from core import entry_records as entries_mod
        return statements_payload(entries, month, today=today,root=root, initial_month=note_files.first_reporting_month(root),
                                  accounting_version=version,
                                  allow_empty=allow_empty,
                                  ccys=ccys if issued_currencies is None else CurrencyScope(issued_currencies, base_of(ccys)),
                                  require_reporting=issued_currencies is None,
                                  fixed_currencies=issued_currencies is not None,
                                  counterparty_presentation=counterparty_presentation,
                                  cashflow_presentation=cashflow_presentation,
                                  eq_tech=technical_equity,
                                  notes_of=notes_of if notes_version is not None else None,
                                  ids_of=lambda es: entries_mod.classify(
                                      root,es,issued_scope=issued_scope,entry_files=entry_files))
    except NoMonth as e:
        raise ArchiveError(f"{month} 无法物化归档报表：{e}") from e


def _issued_voucher_scope(manifest, saved):
    month, archive = manifest["month"], manifest["archive"]
    journal = json.loads(saved).get("journal", [])
    roots = set()
    for row in journal:
        ref = row.get("voucher_ref")
        if ref is None:
            continue
        locator = ref["locator"]
        payload = json.loads(urlsafe_b64decode(locator + "=" * (-len(locator) % 4)))
        if not isinstance(payload, dict) or (payload.get("v"), payload.get("month"),
                payload.get("archive"), payload.get("stage")) != (1, month, archive, "posted"):
            raise ArchiveError("已发行凭证定位缺少有效的月份或版本依据")
        roots.add(IssuedVoucherScope(payload.get("root"), month, archive).root_key)
    if len(roots) > 1:
        raise ArchiveError("已发行凭证的账本范围不一致")
    if "voucher_scope" in manifest:
        value = manifest["voucher_scope"]
        if (not isinstance(value, dict) or set(value) != {"version", "root"}
                or type(value["version"]) is not int or value["version"] != 1):
            raise ArchiveError("已发行凭证的账本范围格式不受支持")
        scope = IssuedVoucherScope(value["root"], month, archive)
        if roots and roots != {scope.root_key}:
            raise ArchiveError("已发行凭证与清单声明的账本范围不一致")
        return scope
    # Old editions carry the original scope only in the verified issued rows.
    return IssuedVoucherScope(next(iter(roots)), month, archive) if roots else None


def render_frozen(frozen, doc, saved, *, materialize, replacement_scope=None):
    """Render one frozen accounting input, with optional new voucher locators."""
    try:
        scope = _issued_voucher_scope(doc, saved)
        created = date.fromisoformat(str(doc.get("financial_rendered_on", doc["created_at"]))[:10])
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ArchiveError("已发行报表缺少有效的重放依据") from exc
    # Rates have always been emitted in the exact order of the report
    # currency domain. Keep that frozen issuer choice on legacy replay.
    from core.statement_payloads import issued_presentations

    saved_payload = json.loads(saved)
    notes_version = None
    if "notes" in saved_payload:
        saved_notes = saved_payload["notes"]
        notes_version = saved_notes.get("version") if isinstance(saved_notes, dict) else None
        if type(notes_version) is not int or notes_version not in (notes.LEGACY_NOTES_VERSION, 2, notes.NOTES_VERSION):
            raise ArchiveError("已发行报表的附注版本不支持重放")
    issued_rates = saved_payload.get("rates")
    if not isinstance(issued_rates, dict):
        raise ArchiveError("已发行报表缺少可重演的币种口径")
    issued_currencies = tuple(issued_rates)
    try:
        presentations = issued_presentations(saved_payload)
    except ValueError as exc:
        raise ArchiveError(str(exc)) from exc
    return materialize(frozen, doc["month"], created, issued_scope=replacement_scope or scope,
                       issued_currencies=issued_currencies, notes_version=notes_version, **presentations), scope


def replay_statements(adir, *, read_edition, materialize):
    """Rebuild the complete issued statements from the checked frozen inputs."""
    adir = Path(adir).resolve()
    doc, saved = read_edition(adir)
    rebuilt, scope = render_frozen(adir / "inputs", doc, saved, materialize=materialize)
    if statement_bytes(rebuilt) != saved:
        if scope is None:
            raise ArchiveError("旧发行档案缺少可核验的原凭证范围或完整重放依据")
        raise ArchiveError("重放结果与已发行报表字节不一致")
    return rebuilt
