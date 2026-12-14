"""Value and location conventions shared by source identification consumers."""
import hashlib
import json
from pathlib import Path

from core.contracts.errors import CorrectionError
from core.contracts.operation_paths import SOURCE_PUBLISHING, source_result_path as result_path
from core.contracts.source_formats import API_FILES

INDEX_DIR = "ledger/source-extraction"
APPROVED_FINANCIAL_FACTS_PATH = 'evidence/approved-financial-facts.yaml'
INVESTMENT_REWARDS_PATH = "evidence/investment-rewards.yaml"
PUBLICATION = SOURCE_PUBLISHING
CONFIG_FILES = ("accounts.bean", "config/setup.yaml", "config/rules.yaml",
                "config/policy.yaml", "config/policy-changes.yaml", "config/wallet-funding.json")
PARSER_CONFIG_FILES = ("config/setup.yaml", "config/policy.yaml", "config/policy-changes.yaml", "config/wallet-funding.json")


def error(detail, field=None, status=409, code="source_extraction_conflict"):
    return CorrectionError(detail, field, code, status)


def overlay_error(detail, field=None, code="source_correction_stale", status=409):
    return CorrectionError(detail, field, code, status)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def index_path(root, month):
    return Path(root) / INDEX_DIR / f"{month}.json"


def attempt_path(root, month):
    return Path(root) / "runs" / f"source-attempts-{month}.json"


def _id(channel, account_id, kind, slot=None):
    return "src-" + digest([channel, account_id, kind, slot])[:32]


def parser_config(config):
    return {name: config[name] for name in PARSER_CONFIG_FILES if name in config}
