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
    create_upload_url,
    parse_document,
    get_job_status,
    get_job_results,
    parse_pdf_to_rows,
    transcribe_audio,
    parse_voice_expense,
    judge_reconciliation,
)
from app.schemas.expense import ParsedPdfRow
from app.schemas.reconcile import ReconcileVerdict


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
            if not upload_url:
                print(f"Could not obtain upload URL. Raw response: {upload_resp}")
                return 1
            import requests
            resp = requests.put(
                upload_url,
                data=file_bytes,
                headers={"Content-Type": "application/pdf"},
                timeout=60,
            )
            resp.raise_for_status()
            parse_resp = parse_document(file=file_bytes)
            job_id = parse_resp.get("job_id")
            if not job_id:
                print("No job_id in parse response")
                return 1
            import time
            for _ in range(60):
                status = get_job_status(job_id=job_id)
                if status.get("status") == "completed":
                    break
                if status.get("status") in ("failed", "error"):
                    raise RuntimeError(f"Job failed with status: {status.get('status')}")
                time.sleep(1)
            else:
                raise RuntimeError("Job polling timed out after 60 iterations")
            results = get_job_results(job_id=job_id)
            print(f"results type: {type(results)}")
            print(f"results keys: {list(results.keys()) if isinstance(results, dict) else 'N/A'}")
            print(f"results preview: {str(results)[:500]}")
            if results.get("documents") and results["documents"] and results["documents"][0].get("pages") and results["documents"][0]["pages"] and results["documents"][0]["pages"][0]:
                print(list(results["documents"][0]["pages"][0].keys()))
                print(str(results["documents"][0]["pages"][0])[:800])
            # Debug: print first block containing "<table"
            found = False
            for doc in results.get("documents", []):
                if found:
                    break
                for page in doc.get("pages", []):
                    if found:
                        break
                    for block in page.get("blocks", []):
                        text = block.get("text", "")
                        if "<table" in text.lower():
                            print(text[:1500])
                            found = True
                            break
            rows = parse_pdf_to_rows(results)
            print("Parsed PDF rows:")
            for r in rows:
                print(f"  {r}")
        except Exception as e:
            print(f"PDF processing failed: {e}")
            import traceback
            traceback.print_exc()
            return 1

    if args.audio:
        audio_path = Path(args.audio)
        if not audio_path.exists():
            print(f"Audio file not found: {audio_path}")
            return 1
        with open(audio_path, "rb") as f:
            file_bytes = f.read()
        transcript, lang = transcribe_audio(file_bytes)
        print(f"Transcript: {transcript!r}, language: {lang!r}")
        voice = parse_voice_expense(transcript, detected_language=lang)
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
