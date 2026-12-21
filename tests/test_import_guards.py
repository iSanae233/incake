"""Exercise ambiguous identifiers and conflicting confirmations without network access."""
from collections import UserDict
from datetime import date
from decimal import Decimal

import pytest

from core import credential_validation
from core.contracts.source_errors import SourceError
from core.journal.core import amount, data
from importers.wallet_evidence import WalletEvidence, match
from importers.wise_protocol import default_profile


@pytest.mark.parametrize("profiles", [[{"id": 1}, {"id": 2}], [{"id": 2}, {"id": 1}]])
def test_wise_ambiguous_profiles_stop_before_financial_requests(monkeypatch, profiles):
    calls = []

    def reply(self, method, url, phase, **kwargs):
        calls.append(url)
        assert url.endswith("/v1/profiles")
        return profiles

    monkeypatch.setattr(credential_validation._Client, "json", reply)
    with pytest.raises(SourceError) as error:
        default_profile(profiles)
    assert error.value.reason == "profile_ambiguous"
    result = credential_validation.verify("wise", {"token": "sample", "baseAccount": "1"})
    assert result["state"] == "failed"
    assert result["code"] == "wise_profile_ambiguous"
    assert "Wise" in result["message"]
    assert len(calls) == 1


def test_wise_single_profile_and_malformed_response():
    assert default_profile([{"id": 7}]) == {"id": 7}
    for profiles in ([], {}, [None], [{}]):
        with pytest.raises(SourceError) as error:
            default_profile(profiles)
        assert error.value.reason == "protocol"


def ambiguous_payments():
    day = date(2026, 1, 1)
    account = "Assets:Bank"
    value = Decimal("-10.00")
    leg = data.Posting(account, amount.Amount(value, "CNY"), None, None, None, None)
    banks = [data.Transaction({}, day, "*", "Shop", "Payment", frozenset(), frozenset(), [leg])
             for _ in range(2)]
    wallets = [WalletEvidence("sample.xlsx", account, "Assets:Wallet", day, value, "CNY",
                              "Shop", "Payment", serial=serial) for serial in ("A", "B")]
    return banks, wallets


@pytest.mark.parametrize("choices", [
    None, [(0, 1)], {0: []}, {False: 1}, {1: 0.0}, {0: 1, 1: -1}, {0: 1, 2: 0}, {0: 0, 1: 0},
])
def test_invalid_confirmations_preserve_the_entire_ambiguous_group(choices):
    banks, wallets = ambiguous_payments()
    original = match(banks, wallets)
    assert original["bank_states"] == ["ambiguous", "ambiguous"]
    assert match(banks, wallets, resolve=lambda edges: choices) == original


def test_callback_cannot_add_candidates_or_partially_apply_broken_items():
    banks, wallets = ambiguous_payments()
    original = match(banks, wallets)

    def stale(edges):
        edges.append((0, 2))
        return {0: 2, 1: 1}

    class Broken(dict):
        def items(self):
            yield 0, 1
            raise ValueError("incomplete choices")

    assert match(banks, wallets, resolve=stale) == original
    assert match(banks, wallets, resolve=lambda edges: Broken()) == original


def test_valid_confirmation_leaves_a_unique_remaining_payment():
    banks, wallets = ambiguous_payments()
    result = match(banks, wallets, resolve=lambda edges: UserDict({0: 1}))
    assert result["matches"] == [{"bank_index": 0, "wallet_index": 1},
                                 {"bank_index": 1, "wallet_index": 0}]
