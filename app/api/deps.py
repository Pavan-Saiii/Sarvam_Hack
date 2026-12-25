from collections.abc import Callable

from fastapi import HTTPException, status

from app.schemas.ingestion import ParsedVoiceExpense
from app.services.pdf_ingestion import ParsedPdfBatch
from app.services.reconciler import AiJudge

PdfParser = Callable[[bytes, str], ParsedPdfBatch]
VoiceParser = Callable[[bytes, str], list[ParsedVoiceExpense]]


def get_pdf_parser() -> PdfParser:
    """Provide the PDF parser callable (wired to app/services/sarvam/ when merged)."""
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="PDF parser integration (app/services/sarvam) is not available yet.",
    )


def get_voice_parser() -> VoiceParser:
    """Provide the voice parser callable (wired to app/services/sarvam/ when merged)."""
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Voice parser integration (app/services/sarvam) is not available yet.",
    )


def get_ai_judge() -> AiJudge | None:
    """Provide the Layer 2 AI Judge callable, or None to fall back to needs_review."""
    return None
