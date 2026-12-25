import json
import re
from datetime import datetime, timezone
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
                "from the transcript. Return valid JSON matching the ParsedVoiceExpense schema. "
                "If no date or time is mentioned in the transcript, return null for occurred_at. "
                "Otherwise return an ISO-8601 timestamp with timezone offset (e.g. +05:30)."
            ),
        },
        {
            "role": "user",
            "content": f"Transcript: {transcript}\nDetected language: {detected_language or 'unknown'}",
        },
    ]
    raw = client._call(messages)
    occ = raw.get("occurred_at")
    if isinstance(occ, str) and occ:
        try:
            dt = datetime.fromisoformat(occ)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            raw["occurred_at"] = dt.astimezone(timezone.utc)
        except Exception:
            raw["occurred_at"] = None
    else:
        raw["occurred_at"] = None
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
    lines = [f"Incoming PDF row:"]
    lines.append(f"- amount: {pdf_row.amount}")
    lines.append(f"- occurred_at: {pdf_row.occurred_at.isoformat()}")
    lines.append(f"- description: {pdf_row.description}")
    lines.append(f"- payment_mode: {pdf_row.payment_mode}")
    lines.append("Candidates:")
    for c in candidates:
        lines.append(f"- id={c.get('id')}, amount={c.get('amount')}, status={c.get('status')}")
    user_content = "\n".join(lines)
    messages = [
        {
            "role": "system",
            "content": (
                'You are a reconciliation judge. Return ONLY a JSON object matching: {"action": "merge", "matched_expense_id": 1, "confidence": 0.92, "reason": "Same amount and timestamp within 24h"}. Do NOT echo the input pdf_row. action must be one of: merge, insert, ask_user.'
            ),
        },
        {
            "role": "user",
            "content": user_content,
        },
    ]
    try:
        raw = client._call(messages, temperature=0.0)
        return ReconcileVerdict(**raw)
    except (json.JSONDecodeError, ValidationError, ValueError) as exc:
        print(f"Raw LLM content: {client._last_raw_content}")
        return ReconcileVerdict(action="ask_user", matched_expense_id=None, confidence=0.0, reason=f"LLM parse/validation error: {exc}")
