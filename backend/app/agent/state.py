from operator import add
from typing import Annotated, TypedDict


class InvestigationState(TypedDict, total=False):
    investigation_id: str
    alert_id: str
    account: str
    currency: str
    ref_ts: str | None
    baseline: dict
    motifs: dict
    cycles: dict
    subgraph: dict
    chunks: list
    screening: dict
    sql_timed_out: bool
    transaction_count: int
    score: dict
    status: str
    masked_evidence: dict
    draft: dict
    rehydrated: dict
    citation_errors: list
    retry_count: int
    llm_calls: Annotated[int, add]
    stages: Annotated[list, add]
