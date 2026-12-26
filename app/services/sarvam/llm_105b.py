import json
import logging
import re
from datetime import datetime
from decimal import Decimal
from typing import Any, List

import httpx
from pydantic import ValidationError
from sarvamai.core.api_error import ApiError

from app.core.timezone import IST, UTC
from app.db.models import PaymentMode, TransactionType
from app.schemas.ingestion import ParsedPdfRow, ParsedVoiceExpense
from app.schemas.reconcile import ReconcileVerdict
from app.services.sarvam.client import (
    SarvamAPIError,
    SarvamServiceError,
    get_sarvam_client,
)

logger = logging.getLogger(__name__)


class LLMParseError(SarvamServiceError):
    """Raised when the LLM returns empty, malformed, or schema-invalid JSON."""


class _LLM105BClient:
    def __init__(self):
        self.client = get_sarvam_client()
        self._last_raw_content: str = ""

    def _call(
        self,
        messages: List[dict],
        model: str = "sarvam-105b",
        temperature: float = 0.2,
    ) -> Any:
        try:
            resp = self.client.chat.completions(
                messages=messages,
                model=model,
                temperature=temperature,
                reasoning_effort=None,
                response_format={"type": "json_object"},
            )
        except (ApiError, httpx.HTTPError) as exc:
            raise SarvamAPIError(f"Sarvam chat.completions failed: {exc}") from exc

        if not resp.choices:
            self._last_raw_content = ""
            logger.warning("Sarvam LLM returned empty choices")
            raise LLMParseError("LLM returned no choices.")

        choice = resp.choices[0]
        message = choice.message
        raw = message.content
        if raw is None:
            self._last_raw_content = ""
            logger.warning("Sarvam LLM returned None content")
            raise LLMParseError("LLM returned empty content (None).")

        # Strip markdown code fences
        raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.MULTILINE)
        raw = re.sub(r"\s*```\s*$", "", raw, flags=re.MULTILINE)
        self._last_raw_content = raw

        if not raw.strip():
            logger.warning("Sarvam LLM returned blank content")
            raise LLMParseError("LLM returned empty content.")

        try:
            return json.loads(raw, parse_float=Decimal)
        except json.JSONDecodeError as exc:
            logger.warning("Failed to parse LLM JSON content: %s", raw)
            raise LLMParseError(f"LLM returned invalid JSON: {exc}") from exc


def _normalize_payment_mode(value: Any) -> PaymentMode:
    pm = str(value or "unknown").strip().lower()
    if pm == PaymentMode.UPI.value:
        return PaymentMode.UPI
    if pm == PaymentMode.CASH.value:
        return PaymentMode.CASH
    return PaymentMode.UNKNOWN


def _normalize_transaction_type(value: Any) -> TransactionType:
    if value is None:
        return TransactionType.EXPENSE
    tt = str(value).strip().lower()
    if tt == "debit":
        return TransactionType.EXPENSE
    if tt == "credit":
        return TransactionType.INCOME
    try:
        return TransactionType(tt)
    except ValueError:
        return TransactionType.EXPENSE


def _normalize_voice_item(
    item: dict[str, Any],
    *,
    transcript: str,
    detected_language: str | None,
) -> ParsedVoiceExpense:
    raw = dict(item)
    occ = raw.get("occurred_at")
    if isinstance(occ, str) and occ.strip():
        try:
            dt = datetime.fromisoformat(occ.strip())
            if dt.tzinfo is None or dt.utcoffset() is None:
                dt = dt.replace(tzinfo=IST)
            raw["occurred_at"] = dt.astimezone(UTC)
        except ValueError:
            raw["occurred_at"] = None
    elif isinstance(occ, datetime):
        if occ.tzinfo is None or occ.utcoffset() is None:
            occ = occ.replace(tzinfo=IST)
        raw["occurred_at"] = occ.astimezone(UTC)
    else:
        raw["occurred_at"] = None

    if not raw.get("description"):
        raw["description"] = transcript or "Voice expense"

    raw["payment_mode"] = _normalize_payment_mode(raw.get("payment_mode"))
    raw["transaction_type"] = _normalize_transaction_type(raw.get("transaction_type"))
    if raw.get("is_split") is None:
        raw["is_split"] = False

    if not raw.get("transcript"):
        raw["transcript"] = transcript
    if not raw.get("detected_language"):
        raw["detected_language"] = detected_language

    try:
        return ParsedVoiceExpense(**raw)
    except ValidationError as exc:
        logger.warning("Failed to validate ParsedVoiceExpense payload: %s", raw)
        raise LLMParseError(f"Invalid voice expense payload: {exc}") from exc


def parse_voice_expenses(
    transcript: str,
    detected_language: str | None = None,
) -> list[ParsedVoiceExpense]:
    """Parse one or more expenses from a voice transcript."""
    client = _LLM105BClient()
    messages = [
        {
            "role": "system",
            "content": (
                "You are a finance expense parser. "
                "Extract one or more expenses from the transcript and return valid JSON "
                'with an "items" array: {"items": [{amount, occurred_at, description, '
                "category, payment_mode, is_split, transaction_type, detected_language}]}. "
                "payment_mode must be one of: upi, cash, unknown. "
                "If no date or time is mentioned in the transcript, return null for occurred_at. "
                "Otherwise return an ISO-8601 timestamp with IST timezone offset (+05:30)."
            ),
        },
        {
            "role": "user",
            "content": f"Transcript: {transcript}\nDetected language: {detected_language or 'unknown'}",
        },
    ]
    raw = client._call(messages)

    if isinstance(raw, list):
        raw_items = raw
    elif isinstance(raw, dict) and isinstance(raw.get("items"), list):
        raw_items = raw["items"]
    elif isinstance(raw, dict):
        raw_items = [raw]
    else:
        raise LLMParseError(f"Unexpected LLM voice parse structure: {type(raw).__name__}")

    dict_items = [item for item in raw_items if isinstance(item, dict)]
    if not dict_items:
        raise LLMParseError("LLM returned no valid expense items for transcript.")

    return [
        _normalize_voice_item(
            item,
            transcript=transcript,
            detected_language=detected_language,
        )
        for item in dict_items
    ]


def parse_voice_expense(
    transcript: str,
    detected_language: str | None = None,
) -> ParsedVoiceExpense:
    """Parse a single expense from a voice transcript."""
    items = parse_voice_expenses(transcript, detected_language=detected_language)
    return items[0]


def judge_reconciliation(
    pdf_row: ParsedPdfRow,
    candidates: List[dict],
) -> ReconcileVerdict:
    client = _LLM105BClient()
    lines = ["Incoming PDF row:"]
    lines.append(f"- amount: {pdf_row.amount}")
    lines.append(f"- occurred_at: {pdf_row.occurred_at.isoformat()}")
    lines.append(f"- description: {pdf_row.description}")
    lines.append(f"- payment_mode: {pdf_row.payment_mode}")
    lines.append("Candidates:")
    for c in candidates:
        lines.append(
            "- "
            f"id={c.get('id')}, "
            f"amount={c.get('amount')}, "
            f"description={c.get('description')}, "
            f"occurred_at={c.get('occurred_at')}, "
            f"category={c.get('category')}, "
            f"payment_mode={c.get('payment_mode')}, "
            f"status={c.get('status')}"
        )
    user_content = "\n".join(lines)
    messages = [
        {
            "role": "system",
            "content": (
                "You are a reconciliation judge. Return ONLY a JSON object matching: "
                '{"action": "merge", "matched_expense_id": "550e8400-e29b-41d4-a716-446655440000", '
                '"confidence": 0.92, "reason": "Same amount and timestamp within 24h"}. '
                "Do NOT echo the input pdf_row. action must be one of: merge, insert, ask_user. "
                "matched_expense_id must be one of the provided candidate UUIDs, or null when "
                "action is insert or ask_user. confidence must be a float from 0.0 to 1.0."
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
    except (
        SarvamServiceError,
        json.JSONDecodeError,
        ValidationError,
        ValueError,
        TypeError,
    ) as exc:
        logger.warning("Reconciliation judge parse/validation error; raw=%r", client._last_raw_content)
        return ReconcileVerdict(
            action="ask_user",
            matched_expense_id=None,
            confidence=0.0,
            reason=f"LLM parse/validation error: {exc}",
        )
