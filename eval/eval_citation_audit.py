"""Measure citation verifier decisions on a fixed batch of drafts."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.citation_verifier import verify_citations
from app.services.risk_score import score_investigation

EVIDENCE = {
    "transactions": [{"tx_id": "TX1", "amount": "25000.00"}],
    "screening_hits": [{"hit_id": "os-1"}],
    "chunks": [{"chunk_id": "rf-02", "section": "FIU-IND RF-02", "body": "Cite every hop in the loop."}],
}

CASES = [
    {
        "name": "valid",
        "expect_errors": False,
        "draft": {
            "subject_summary": "Amount 25000.00 [TX:TX1].",
            "detected_typology": "cycle",
            "grounds_of_suspicion_gs1": [
                {"text": 'Amount 25000.00 [TX:TX1] "Cite every hop in the loop." [RULE:rf-02] [OS:os-1].'}
            ],
            "recommended_action": "review",
        },
    },
    {
        "name": "fabricated_tx",
        "expect_errors": True,
        "draft": {
            "subject_summary": "Amount 25000.00 [TX:TX-FAKE].",
            "detected_typology": "cycle",
            "grounds_of_suspicion_gs1": [{"text": "See [TX:TX-FAKE]."}],
            "recommended_action": "review",
        },
    },
    {
        "name": "amount_mismatch",
        "expect_errors": True,
        "draft": {
            "subject_summary": "Amount 25000.01 [TX:TX1].",
            "detected_typology": "cycle",
            "grounds_of_suspicion_gs1": [{"text": "Amount 25000.01 [TX:TX1]."}],
            "recommended_action": "review",
        },
    },
    {
        "name": "unknown_rule",
        "expect_errors": True,
        "draft": {
            "subject_summary": "Rule [RULE:missing].",
            "detected_typology": "cycle",
            "grounds_of_suspicion_gs1": [{"text": "See [RULE:missing]."}],
            "recommended_action": "review",
        },
    },
]


def main() -> None:
    fabricated = 0
    mismatch = 0
    abstain_ok = 0
    abstain_cases = 0
    for case in CASES:
        errors = verify_citations(case["draft"], EVIDENCE)
        failed = bool(errors)
        if case["name"] == "fabricated_tx" and failed:
            fabricated += 1
        if case["name"] == "amount_mismatch" and failed:
            mismatch += 1
        abstain_cases += 1
        if failed == case["expect_errors"]:
            abstain_ok += 1
        print(f"{case['name']}: errors={len(errors)} abstain={failed}")

    thin = score_investigation(
        z_score=4.0,
        motifs={"structuring": True},
        cycle_count=0,
        screening_status="OK",
        screening_hits=0,
        sql_timed_out=False,
        transaction_count=1,
        typology_hit=False,
    )
    abstain_cases += 1
    if thin["status"] == "MANUAL_QUEUE":
        abstain_ok += 1
    print(f"thin_evidence: status={thin['status']}")
    print(f"fabricated_citation_caught={fabricated}/1")
    print(f"amount_mismatch_caught={mismatch}/1")
    print(f"abstention_accuracy={abstain_ok}/{abstain_cases}")


if __name__ == "__main__":
    main()
