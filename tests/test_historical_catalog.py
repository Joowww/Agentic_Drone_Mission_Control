"""Archival metadata stays byte-equivalent, optional and bound to immutable content hashes."""
import json
from pathlib import Path
import pytest
from multiagent import historical_identifiers as hist


@pytest.fixture(autouse=True)
def reset_catalog():
    hist._catalog.cache_clear();yield;hist._catalog.cache_clear()


def test_pinned_local_archive_and_private_catalog_have_identical_values(tmp_path,monkeypatch):
    if not hist.catalog_available():pytest.skip('optional pinned archival catalog is not part of this source distribution')
    expected=hist._catalog()
    path=tmp_path/'catalog.json';path.write_text(json.dumps(dict(schema='tfg.historical-catalog/1',values=expected)))
    monkeypatch.setenv('TFG_PRIVATE_ARCHIVE_CATALOG',str(path));hist._catalog.cache_clear()
    assert hist._catalog()==expected


def test_altered_or_missing_catalog_is_refused_without_synthesizing_history(tmp_path,monkeypatch):
    path=tmp_path/'catalog.json';path.write_text(json.dumps(dict(schema='tfg.historical-catalog/1',values={})))
    monkeypatch.setenv('TFG_PRIVATE_ARCHIVE_CATALOG',str(path))
    with pytest.raises(hist.HistoricalEvidenceUnavailable):hist._catalog()
    path.unlink()
    with pytest.raises(hist.HistoricalEvidenceUnavailable):hist._catalog()


def test_source_only_distribution_without_private_archive_remains_explicitly_unavailable(monkeypatch):
    monkeypatch.delenv('TFG_PRIVATE_ARCHIVE_CATALOG',raising=False)
    # Remove only materialized constants. delattr would invoke the lazy reader
    # and fail while preparing this fixture when the archive is already absent.
    for field in hist.ARCHIVAL_FIELDS:monkeypatch.delitem(hist.__dict__,field,raising=False)
    monkeypatch.setattr(hist,'ARCHIVE_BLOB','0'*40)
    assert hist.catalog_available()is False
    with pytest.raises(hist.HistoricalEvidenceUnavailable):getattr(hist,next(iter(hist.ARCHIVAL_FIELDS)))
