import json
import re
from decimal import Decimal
from typing import List
from pydantic import BaseModel, ValidationError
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
        # Strip markdown code fences
        raw = re.sub(r'^```(?:json)?\s*', '', raw, flags=re.MULTILINE)
        raw = re.sub(r'\s*```\s*$', '', raw, flags=re.MULTILINE)
        self._last_raw_content = raw
        return json.loads(raw, parse_float=Decimal)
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
    if not raw.get("description"):
        raw["description"] = transcript or "Voice expense"
    pm = str(raw.get("payment_mode") or "unknown").strip().lower()
    if pm not in {"upi", "cash", "card", "unknown"}:
        pm = "unknown"
    raw["payment_mode"] = pm
    raw.setdefault("transcript", transcript)
    raw.setdefault("detected_language", detected_language)
    if not raw.get("occurred_at"):
        raw["occurred_at"] = None
    return ParsedVoiceExpense(**raw)
def judge_reconciliation(pdf_row: ParsedPdfRow, candidates: List[dict]) -> ReconcileVerdict:
    client = _LLM105BClient()
    payload = {
        "pdf_row": pdf_row.model_dump(mode="json"),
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
            "content": json.dumps({"pdf_row": pdf_row.model_dump(mode="json"), "candidates": candidates}, default=str),
        },
    ]
    try:
        raw = client._call(messages)
    except (json.JSONDecodeError, ValidationError, ValueError) as exc:
        print(f"Raw LLM content: {client._last_raw_content}")
        return ReconcileVerdict(action="ask_user", matched_expense_id=None, confidence=0.0, reason=f"LLM parse/validation error: {exc}")
    return ReconcileVerdict(**raw)
