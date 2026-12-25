#!/usr/bin/env python
"""Smoke-test script for Sarvam service wrappers.

Run with --pdf and/or --audio. Calls real service wrappers (no mocks).
"""
import sys
import argparse
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import List

# Ensure repo root is on path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.sarvam import (
    parse_pdf_to_rows,
    transcribe_audio,
    parse_voice_expense,
    judge_reconciliation,
)
from app.schemas.expense import ParsedPdfRow
from app.schemas.reconcile import ReconcileVerdict


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke-test Sarvam wrappers")
    parser.add_argument("--pdf", action="store_true", help="Run PDF parsing smoke test")
    parser.add_argument("--audio", action="store_true", help="Run audio transcription + voice parsing smoke test")
    args = parser.parse_args(argv)

    if args.pdf:
        fake_payload = {
            "data": [
                {
                    "amount": "120.00",
                    "occurred_at": "2024-06-01T09:30:00+05:30",
                    "description": "Grocery",
                    "utr_id": None,
                    "source": "pdf_phonepe",
                    "payment_mode": "upi",
                    "transaction_type": "expense",
                    "raw_text": None,
                }
            ]
        }
        rows = parse_pdf_to_rows(fake_payload)
        print("Parsed PDF rows:")
        for r in rows:
            print(f"  {r}")

    if args.audio:
        fake_audio = b"dummy audio bytes"
        transcript, lang = transcribe_audio(fake_audio)
        print(f"Transcript: {transcript!r}, language: {lang!r}")
        voice = parse_voice_expense(transcript)
        print(f"Parsed voice expense: {voice}")

    # Fake 1-row PDF + 2-candidate payload for judge_reconciliation
    pdf_row = ParsedPdfRow(
        amount=Decimal("50.00"),
        occurred_at=datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc),
        description="Test",
        utr_id=None,
        source="pdf",
        payment_mode="upi",
        transaction_type="expense",
        raw_text=None,
    )
    candidates = [{"id": 1, "amount": Decimal("50.00"), "status": "draft"}, {"id": 2, "amount": Decimal("50.00"), "status": "verified"}]
    verdict = judge_reconciliation(pdf_row, candidates)
    print(f"Judge verdict: action={verdict.action}, confidence={verdict.confidence}, reason={verdict.reason}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
