"""Deterministic scorecard. Screening or SQL failure never auto-closes."""

from __future__ import annotations

from app.constants import DRAFT_THRESHOLD, MIN_EVIDENCE_TRANSACTIONS, Z_HARD, Z_SOFT

AUTO_CLOSED = "AUTO_CLOSED"
MANUAL_QUEUE = "MANUAL_QUEUE"
DRAFT = "DRAFT"


def score_investigation(
    *,
    z_score: float | None,
    motifs: dict,
    cycle_count: int,
    screening_status: str,
    screening_hits: int,
    sql_timed_out: bool,
    transaction_count: int,
    typology_hit: bool,
) -> dict:
    if sql_timed_out or screening_status != "OK":
        return {
            "status": MANUAL_QUEUE,
            "score": 0,
            "hard": [],
            "points": {},
            "reason": "sql_timeout" if sql_timed_out else "screening_failed",
        }

    points: dict[str, int] = {}
    if z_score is not None and z_score >= Z_HARD:
        points["velocity_z"] = 25
    elif z_score is not None and z_score >= Z_SOFT:
        points["velocity_z"] = 10
    motif_hit = bool(
        motifs.get("structuring") or motifs.get("fan_out") or motifs.get("fan_in") or motifs.get("pass_through")
    )
    if motifs.get("structuring"):
        points["structuring"] = 20
    if motifs.get("fan_out") or motifs.get("fan_in"):
        points["fan"] = 20
    if motifs.get("pass_through"):
        points["pass_through"] = 20
    if typology_hit:
        points["typology"] = 10

    hard: list[str] = []
    if screening_hits > 0:
        hard.append("sanctions_or_pep")
    if cycle_count > 0:
        hard.append("cycle_72h")
    if motif_hit and z_score is not None and z_score >= Z_HARD:
        hard.append("motif_and_velocity")

    score = sum(points.values())
    evidence_ok = transaction_count >= MIN_EVIDENCE_TRANSACTIONS
    escalate = bool(hard) or score >= DRAFT_THRESHOLD
    if escalate and not evidence_ok:
        status = MANUAL_QUEUE
        reason = "thin_evidence"
    elif escalate:
        status = DRAFT
        reason = "escalate"
    else:
        status = AUTO_CLOSED
        reason = "below_threshold"
    return {
        "status": status,
        "score": score,
        "hard": hard,
        "points": points,
        "reason": reason,
    }
