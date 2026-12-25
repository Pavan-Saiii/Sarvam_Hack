import json
import re
from typing import List
from pydantic import BaseModel
from sarvamai import SarvamAI
from app.services.sarvam.client import get_sarvam_client
from app.schemas.expense import ParsedPdfRow, ParsedVoiceExpense
from app.schemas.reconcile import ReconcileVerdict
class _LLM105BClient:
    def __init__(self):
        self.client = get_sarvam_client()
    def _call(
        self,
        messages: List[dict],
        model: str = "sarvam-105b",
        temperature: float = 0.2,
    ) -> dict:
        resp = self.client.chat.completions(
            messages=messages,
            model=model,
            temperature=temperature,
            response_format={"type": "json_object"},
        )
        choice = resp.choices[0]
        message = choice.message
        raw = message.content
        if raw is None:
            raw = ""
        return json.loads(raw)
def parse_voice_expense(transcript: str, detected_language: str | None = None) -> ParsedVoiceExpense:
    client = _LLM105BClient()
    messages = [
        {
            "role": "system",
            "content": (
                "You are a finance expense parser. "
                "Extract amount, occurred_at, description, category, payment_mode, is_split, and detected_language "
                "from the transcript. Return valid JSON matching the ParsedVoiceExpense schema."
            ),
        },
        {
            "role": "user",
            "content": f"Transcript: {transcript}\nDetected language: {detected_language or 'unknown'}",
        },
    ]
    raw = client._call(messages)
    return ParsedVoiceExpense(**raw)
def judge_reconciliation(pdf_row: ParsedPdfRow, candidates: List[dict]) -> ReconcileVerdict:
    client = _LLM105BClient()
    payload = {
        "pdf_row": pdf_row.model_dump(),
        "candidates": candidates,
    }
    messages = [
        {
            "role": "system",
            "content": (
                "You are a reconciliation judge. "
                "Given one PDF row and 1-3 SQL candidates, return a strict JSON object with keys: action, matched_expense_id, confidence, reason. "
                "action must be one of merge, insert, ask_user."
            ),
        },
        {
            "role": "user",
            "content": str(payload),
        },
    ]
    try:
        raw = client._call(messages)
    except Exception:
        return ReconcileVerdict(action="ask_user", matched_expense_id=None, confidence=0.0, reason="LLM returned malformed JSON")
    return ReconcileVerdict(**raw)
