"""Synthetic tests for the hackathon's exact evidence verdict vocabulary."""

import pytest
from pydantic import ValidationError

from paper_auditor.schemas import EvidenceCheckItem


@pytest.mark.parametrize("verdict", ["Verified", "Contradicted", "Cannot be assessed"])
def test_official_verdicts_are_accepted(verdict: str):
    item = EvidenceCheckItem(
        claim_number=1,
        claim="Synthetic claim",
        verdict=verdict,
        rationale="Synthetic evidence rationale",
    )

    assert item.verdict == verdict


@pytest.mark.parametrize("legacy", ["Supported", "Partially supported", "Not supported"])
def test_legacy_verdicts_are_rejected(legacy: str):
    with pytest.raises(ValidationError):
        EvidenceCheckItem(
            claim_number=1,
            claim="Synthetic claim",
            verdict=legacy,
            rationale="Synthetic evidence rationale",
        )
