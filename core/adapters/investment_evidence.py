"""Read the persisted investment reward confirmation document."""
from pathlib import Path
import hashlib
import yaml

from core.adapters.policy_documents import FilePolicyInputs
from core.domain.accounting_policy import setting
from core.domain import investment_facts
from core.domain.investment_facts import InvestmentSourceError

from core.contracts.source_evidence import INVESTMENT_REWARDS_PATH as PATH
_policy_files = FilePolicyInputs()


def _reward_document(root):
    from core import read_context
    p=Path(root)/PATH
    if not p.is_file():
        return {"version": 1, "records": []}
    try:doc=read_context.fresh_optional_yaml(p)
    except (OSError,yaml.YAMLError):raise InvestmentSourceError('奖励来源确认资料无法读取') from None
    if (not isinstance(doc,dict) or doc.get('version')!=1 or not isinstance(doc.get('records'),list)
            or not isinstance(doc.get("programs", []), list)
            or not isinstance(doc.get("self_funded", []), list)):
        raise InvestmentSourceError('奖励来源确认资料格式不完整')
    return doc


def read_reward_records(root, month):
    """Read the confirmation and the selected root’s period used by opening records."""
    rows = _reward_document(root)["records"]
    opening = any(isinstance(row, dict) and row.get("opening") is True
                  and isinstance(row.get("basis"), dict)
                  and isinstance(row["basis"].get("date"), str)
                  and row["basis"]["date"][:7] == month for row in rows)
    first_month = setting(_policy_files.projection(root),"fx.first_month") if opening else None
    return rows, first_month


def read_reward_programs(root):
    return _reward_document(root).get("programs", [])


def _save_document(root, document):
    from core.adapters.storage_atomic import replace_bytes

    root = Path(root).resolve()
    path = root / PATH
    if path.resolve() != path:
        raise InvestmentSourceError("奖励来源确认资料不属于当前账本")
    path.parent.mkdir(exist_ok=True)
    replace_bytes(path, yaml.safe_dump(document, allow_unicode=True, sort_keys=False).encode("utf-8"))


def add_reward_program(root, program):
    """Append under the selected root's owning publication lock."""
    document = _reward_document(root)
    programs = document.setdefault("programs", [])
    if program in programs:
        return
    programs.append(program)
    _save_document(root, document)


def self_funded_ids(root, month):
    return {row["id"] for row in _reward_document(root).get("self_funded", [])
            if isinstance(row, dict) and row.get("month") == month and isinstance(row.get("id"), str)}


def save_funding_confirmation(root, reward_records):
    """Save a decision about a purchase already present in the adopted source."""
    records = [{**record, investment_facts.ADOPTED_PURCHASE: True} for record in reward_records]
    _save_document(root, prepare_confirmed_records(root, records))


def prepare_confirmed_records(root, records):
    """Prepare a complete confirmation document without altering live or issued files."""
    document = _reward_document(root)
    existing = {record["basis_revision"]: record for record in document["records"]}
    for record in records:
        key = record["basis_revision"]
        former = existing.get(key)
        if former is not None and any(former.get(field) != record[field]
                                      for field in ("basis", "confirmed", "income_account")):
            raise InvestmentSourceError("已有不同的逐笔确认，请保留并先核对原决定")
        existing.setdefault(key, record)
    return {**document, "records": list(existing.values())}


def candidate_inputs(root, month, *, source_reads):
    """Read the adopted aggregate and its original-file revisions as one input."""
    from core.journal.core.data import Transaction
    from core.journal.parser import parser
    from core.adapters.extract_sections import extracted_sources, read_extract_trailer
    from core.contracts.source_formats import with_sources

    path = Path(root) / "ledger" / f"extracted-{month}.bean"
    if not path.is_file():
        return [], {}
    index = source_reads.read_index(root, month)
    if index is None:
        fingerprints = (read_extract_trailer(path) or {}).get("inputs", {})
    else:
        if not index.get("aggregate") or index["aggregate"] != source_reads.aggregate_digest(root, month):
            raise InvestmentSourceError("来源识别结果已变化，请重新识别")
        fingerprints = {name: sha for bundle in index["sources"].values()
                        if bundle["descriptor"]["channel_id"] == "za_invest" for name, sha in bundle["inputs"].items()}
    entries, errors, _ = parser.parse_file(str(path))
    if errors:
        raise InvestmentSourceError("已有识别结果无法读取，请更新本期来源")
    return with_sources([entry for entry in entries if isinstance(entry, Transaction)], extracted_sources(path)), fingerprints


def adopted_reward_dependencies_current(root, month, accepted, *, source_reads):
    """Allow an old exact reward decision to use its original adopted purchase."""
    from core.investment_sources import can_replay_legacy_rewards

    if source_reads.read_index(root, month) is None:
        from core.adapters.extract_sections import extracted_sources, read_extract_trailer
        from core.application.month_inputs import extract_digest

        path = Path(root) / "ledger" / f"extracted-{month}.bean"
        recorded = (read_extract_trailer(path) or {}).get("extract")
        if not recorded or recorded != extract_digest(path, read_sections=extracted_sources):
            return False
    pairs, revisions = candidate_inputs(root, month, source_reads=source_reads)
    return can_replay_legacy_rewards(root, month, accepted, pairs, revisions, source_reads=source_reads)


def source_receipt(root, month, source, expected=None):
    """Observe the original investment statement or its verified frozen receipt."""
    path=Path(root)/'imports'/month/Path(source).name
    if path.is_file():return hashlib.sha256(path.read_bytes()).hexdigest()
    # Issued inputs preserve the extraction's original input hashes, not PDF
    # credentials or a newly fetched replacement document.
    root=Path(root)
    if root.name=='inputs' and (root.parent/'manifest.yaml').is_file():
        from core.month_files import read_extract_trailer
        observed=((read_extract_trailer(root/'ledger'/f'extracted-{month}.bean') or {})
                  .get('inputs') or {}).get(Path(source).name)
        if observed:return observed
        from core.adapters.archive_records import verify
        if expected and not verify(root.parent):
            # Legacy extracts have no input trailer. The approved source record
            # and booked facts are themselves frozen and hash-verified inputs.
            return expected
    raise InvestmentSourceError('已确认奖励的原始结单已缺失，请恢复来源后重新识别')
