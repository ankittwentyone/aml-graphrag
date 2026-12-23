"""Gemini structured STR draft. Called only with an already masked evidence pack."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.config import get_settings


class CitedClaim(BaseModel):
    text: str
    citations: list[str] = Field(default_factory=list)


class STRDraft(BaseModel):
    subject_summary: str
    detected_typology: str
    grounds_of_suspicion_gs1: list[CitedClaim]
    recommended_action: str


def draft_str(masked_evidence: dict, citation_errors: list[str] | None = None) -> STRDraft:
    settings = get_settings()
    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    from google import genai

    correction = ""
    if citation_errors:
        correction = "Fix these citation errors and do not invent identifiers: " + "; ".join(citation_errors)
    prompt = (
        "Write a FIU-IND grounds of suspicion draft from this masked evidence pack only. "
        "Cite transactions as [TX:id], screening hits as [OS:id], and statute chunks as [RULE:id]. "
        "Copy amounts as the exact decimal strings in the pack. Do not convert units.\n"
        f"{correction}\n"
        f"{masked_evidence}"
    )
    client = genai.Client(api_key=settings.gemini_api_key)
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config={
            "response_mime_type": "application/json",
            "response_schema": STRDraft,
        },
    )
    return STRDraft.model_validate_json(response.text)
