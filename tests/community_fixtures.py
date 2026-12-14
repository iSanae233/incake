"""Explicit opt-in for scenarios that exercise the fictional statement readers."""
import pytest


@pytest.fixture
def synthetic_institutions(monkeypatch):
    enable_synthetic_institutions(monkeypatch)


def enable_synthetic_institutions(monkeypatch):
    from core.adapters import community_catalog

    def approved():
        return {
            c['id']: dict(institution_id='synthetic', region='ZZ', aliases=[], name=c['name'],
                          name_en=c['name_en'], export_name=c['name'], export_name_en=c['name_en'],
                          format_id=c['format_id'], product=c['product'], revision=c['mapping_revision'],
                          mapping_sha256=c['mapping_sha256'], identity_required=c['identity_required'],
                          currency_required=c['currency_required'], capabilities=dict(transactions=True))
            for c in community_catalog.providers()
        }
    monkeypatch.setattr(community_catalog, 'reviewed', approved)
