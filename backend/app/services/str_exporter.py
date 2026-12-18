"""FIU-IND JSON and XML package from a rehydrated draft and the audit trail."""

from __future__ import annotations

import json
from xml.etree import ElementTree as ET


def build_package(investigation_id: str, draft: dict, transactions: list[dict], events: list[dict]) -> dict:
    return {
        "report_type": "STR",
        "investigation_id": investigation_id,
        "subject_summary": draft.get("subject_summary", ""),
        "detected_typology": draft.get("detected_typology", ""),
        "grounds_of_suspicion_gs1": draft.get("grounds_of_suspicion_gs1", []),
        "recommended_action": draft.get("recommended_action", ""),
        "transactions": transactions,
        "audit_trail": events,
        "human_signoff_required": True,
    }


def render_json(package: dict) -> str:
    return json.dumps(package, indent=2)


def render_xml(package: dict) -> str:
    root = ET.Element("SuspiciousTransactionReport")
    ET.SubElement(root, "InvestigationId").text = package["investigation_id"]
    ET.SubElement(root, "SubjectSummary").text = package["subject_summary"]
    ET.SubElement(root, "DetectedTypology").text = package["detected_typology"]
    grounds = ET.SubElement(root, "GroundsOfSuspicion")
    for claim in package["grounds_of_suspicion_gs1"]:
        item = ET.SubElement(grounds, "Claim")
        text = claim.get("text", "") if isinstance(claim, dict) else str(claim)
        item.text = text
    annex = ET.SubElement(root, "Transactions")
    for tx in package["transactions"]:
        node = ET.SubElement(annex, "Transaction")
        ET.SubElement(node, "TxId").text = str(tx.get("tx_id", ""))
        ET.SubElement(node, "Amount").text = str(tx.get("amount", ""))
        ET.SubElement(node, "Currency").text = str(tx.get("currency", ""))
    audit = ET.SubElement(root, "AuditTrail")
    for event in package["audit_trail"]:
        node = ET.SubElement(audit, "Event")
        ET.SubElement(node, "Kind").text = str(event.get("kind", ""))
        ET.SubElement(node, "Ts").text = str(event.get("ts", ""))
    ET.indent(root)
    return ET.tostring(root, encoding="unicode")
