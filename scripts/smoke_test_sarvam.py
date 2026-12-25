#!/usr/bin/env python
"""Smoke-test script for Sarvam service wrappers.

Run with --pdf and/or --audio. Calls real service wrappers (no mocks).
"""
import argparse
import sys
import time
import traceback
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import List

import httpx

# Ensure repo root is on path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.schemas.ingestion import ParsedPdfRow
from app.services.sarvam import (
    create_upload_url,
    extract_statement_total_debits,
    get_job_results,
    get_job_status,
    judge_reconciliation,
    parse_document,
    parse_pdf_to_rows,
    parse_voice_expenses,
    transcribe_audio,
)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke-test Sarvam wrappers")
    parser.add_argument("--pdf", type=Path, help="Path to PDF file for live doc_ai parsing")
    parser.add_argument("--audio", type=Path, help="Path to audio file for live transcription")
    args = parser.parse_args(argv)

    if args.pdf:
        pdf_path = Path(args.pdf)
        if not pdf_path.exists():
            print(f"PDF file not found: {pdf_path}")
            return 1
        try:
            with open(pdf_path, "rb") as f:
                file_bytes = f.read()
            upload_resp = create_upload_url(filename=str(pdf_path.name))
            upload_url = upload_resp.get("url")
            upload_id = upload_resp.get("upload_id")
            upload_method = upload_resp.get("method", "PUT")
            upload_headers = upload_resp.get("headers") or {"Content-Type": "application/pdf"}
            if not upload_url or not upload_id:
                print(f"Could not obtain upload URL/ID. Raw response: {upload_resp}")
                return 1
            resp = httpx.request(
                upload_method,
                upload_url,
                content=file_bytes,
                headers=upload_headers,
                timeout=60.0,
            )
            resp.raise_for_status()
            parse_resp = parse_document(upload_ids=upload_id)
            job_id = parse_resp.get("job_id")
            if not job_id:
                print("No job_id in parse response")
                return 1
            for _ in range(60):
                status = get_job_status(job_id=job_id)
                state = str(status.get("status", "")).lower()
                if state in ("completed", "partially_completed"):
                    break
                if state in ("failed", "rejected", "error"):
                    raise RuntimeError(f"Job failed with status: {state}")
                time.sleep(1)
            else:
                raise RuntimeError("Job polling timed out after 60 iterations")
            results = get_job_results(job_id=job_id)
            rows = parse_pdf_to_rows(results)
            total_debits = extract_statement_total_debits(results)
            print(f"Statement total debits: {total_debits}")
            print("Parsed PDF rows:")
            for r in rows:
                print(f"  {r}")
        except Exception as e:
            print(f"PDF processing failed: {e}")
            traceback.print_exc()
            return 1

    if args.audio:
        audio_path = Path(args.audio)
        if not audio_path.exists():
            print(f"Audio file not found: {audio_path}")
            return 1
        with open(audio_path, "rb") as f:
            file_bytes = f.read()
        transcript, lang = transcribe_audio((audio_path.name, file_bytes))
        print(f"Transcript: {transcript!r}, language: {lang!r}")
        voices = parse_voice_expenses(transcript, detected_language=lang)
        print(f"Parsed voice expenses: {voices}")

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
    candidates = [
        {
            "id": "550e8400-e29b-41d4-a716-446655440000",
            "amount": Decimal("50.00"),
            "description": "Test draft",
            "occurred_at": "2024-06-01T09:50:00+00:00",
            "category": "Food",
            "payment_mode": "upi",
            "status": "draft",
        },
        {
            "id": "660e8400-e29b-41d4-a716-446655440001",
            "amount": Decimal("50.00"),
            "description": "Other draft",
            "occurred_at": "2024-06-01T11:00:00+00:00",
            "category": "Snacks",
            "payment_mode": "upi",
            "status": "draft",
        },
    ]
    verdict = judge_reconciliation(pdf_row, candidates)
    print(f"Judge verdict: action={verdict.action}, confidence={verdict.confidence}, reason={verdict.reason}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
