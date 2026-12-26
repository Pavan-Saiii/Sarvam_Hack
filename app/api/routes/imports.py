import asyncio

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import PdfParser, get_ai_judge, get_pdf_parser
from app.db.session import get_db
from app.services.pdf_ingestion import PdfIngestionSummary, ingest_pdf_rows
from app.services.reconciler import AiJudge
from app.services.sarvam import DocumentAIError, SarvamServiceError

router = APIRouter(prefix="/imports", tags=["imports"])

MAX_PDF_UPLOAD_BYTES = 20 * 1024 * 1024


@router.post("/pdf", response_model=PdfIngestionSummary)
async def import_pdf(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    pdf_parser: PdfParser = Depends(get_pdf_parser),
    ai_judge: AiJudge | None = Depends(get_ai_judge),
) -> PdfIngestionSummary:
    """Upload a PhonePe/bank PDF statement and run 3-layer reconciliation."""
    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded PDF file is empty.",
        )
    if len(file_bytes) > MAX_PDF_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Uploaded PDF file exceeds the 20 MB limit.",
        )

    try:
        batch = await asyncio.to_thread(
            pdf_parser, file_bytes, file.filename or "statement.pdf"
        )
    except DocumentAIError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Document AI processing failed: {exc}",
        ) from exc
    except SarvamServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Upstream Sarvam AI service error: {exc}",
        ) from exc

    try:
        summary = ingest_pdf_rows(
            db,
            batch.rows,
            statement_total_debits=batch.statement_total_debits,
            skipped_malformed_rows=batch.skipped_malformed_rows,
            ai_judge=ai_judge,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate UTR conflict while importing PDF transactions.",
        ) from exc

    return summary
