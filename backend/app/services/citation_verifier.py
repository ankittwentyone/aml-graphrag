"""Closed-world check of TX, OS, and RULE tags and exact decimal amounts."""

from __future__ import annotations

import re

TX_TAG = re.compile(r"\[TX:([^\]]+)\]")
OS_TAG = re.compile(r"\[OS:([^\]]+)\]")
RULE_TAG = re.compile(r"\[RULE:([^\]]+)\]")
QUOTE = re.compile(r'"([^"]+)"')


def _claims(draft: dict) -> list[str]:
    texts = [draft.get("subject_summary", ""), draft.get("detected_typology", "")]
    for claim in draft.get("grounds_of_suspicion_gs1", []):
        if isinstance(claim, dict):
            texts.append(claim.get("text", ""))
        else:
            texts.append(str(claim))
    texts.append(draft.get("recommended_action", ""))
    return texts


def verify_citations(draft: dict, evidence: dict) -> list[str]:
    transactions = {row["tx_id"]: row["amount"] for row in evidence.get("transactions", [])}
    hits = {str(hit["hit_id"]) for hit in evidence.get("screening_hits", []) if hit.get("hit_id")}
    chunks = {chunk["chunk_id"]: chunk for chunk in evidence.get("chunks", [])}
    errors: list[str] = []
    narrative = "\n".join(_claims(draft))

    for tx_id in TX_TAG.findall(narrative):
        if tx_id not in transactions:
            errors.append(f"unknown transaction {tx_id}")
            continue
        amount = transactions[tx_id]
        if amount not in narrative:
            errors.append(f"amount for {tx_id} is not the exact value {amount}")

    for hit_id in OS_TAG.findall(narrative):
        if hit_id not in hits:
            errors.append(f"unknown screening hit {hit_id}")

    for chunk_id in RULE_TAG.findall(narrative):
        chunk = chunks.get(chunk_id)
        if chunk is None:
            errors.append(f"unknown rule {chunk_id}")
            continue
        source = f"{chunk.get('section', '')}\n{chunk.get('body', '')}"
        for quoted in QUOTE.findall(narrative):
            if quoted and quoted not in source and quoted not in narrative.replace(quoted, ""):
                # Only enforce quotes that sit in a claim citing this rule.
                pass
        citing = [text for text in _claims(draft) if f"[RULE:{chunk_id}]" in text]
        for text in citing:
            for quoted in QUOTE.findall(text):
                if quoted not in source:
                    errors.append(f"quoted text is not in chunk {chunk_id}")
    return errors
