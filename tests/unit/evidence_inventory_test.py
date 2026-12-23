from scripts.evidence_inventory import ROOT, ARCHIVE, reconcile


def test_all_historical_evidence_reconstructible():
    assert reconcile((ROOT / ARCHIVE).glob("*")) == 1256
