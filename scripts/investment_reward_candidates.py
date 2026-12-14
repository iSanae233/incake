"""List possible source records to compare to a confirmed ZA investment reward."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.adapters.investment_evidence import candidate_inputs, prepare_confirmed_records
from core.adapters.root_binding import FileRootBinding
from core.adapters.root_lock import locked_workspace
from core.composition.publication import guard
from core.composition.source_reads import files as source_reads
from core.contracts.errors import CorrectionError, WalletError
from core.contracts.period import correction_month
from core.investment_sources import InvestmentSourceError, confirmed_reward_records, program_review, review_candidates


def main():
    parser = argparse.ArgumentParser(description="列出可与已核实活动资料比对的众安投资来源")
    parser.add_argument("--root", required=True)
    parser.add_argument("--month", required=True)
    parser.add_argument("--candidate-id", action="append", default=[])
    parser.add_argument("--confirm-candidate", action="append", default=[])
    parser.add_argument("--income-account")
    parser.add_argument("--confirmation-source")
    args = parser.parse_args()
    try:
        root = FileRootBinding().fresh_root(args.root).path
        month = correction_month(args.month)
        with locked_workspace(root):
            guard.require(root, settle_stale=False)
            pairs, fingerprints = candidate_inputs(root, month, source_reads=source_reads)
            result = review_candidates(root, month, pairs, source_reads=source_reads,
                                       source_fingerprints=fingerprints)
            if args.candidate_id:
                _, view = program_review(root, month, pairs, source_reads=source_reads,
                                         source_fingerprints=fingerprints, hinted=args.candidate_id)
                result["review"] = view
            if args.confirm_candidate:
                records = confirmed_reward_records(root, month, pairs, args.confirm_candidate, args.income_account,
                    args.confirmation_source, source_reads=source_reads, source_fingerprints=fingerprints)
                result["reward_document"] = prepare_confirmed_records(root, records)
    except (InvestmentSourceError, CorrectionError, WalletError, OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
