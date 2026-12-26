from collections.abc import Callable

from app.db.models import Expense
from app.schemas.ingestion import ParsedVoiceExpense
from app.schemas.reconcile import ReconcileVerdict
from app.services.pdf_ingestion import ParsedPdfBatch
from app.services.reconciler import AiJudge
from app.services.sarvam import (
    extract_statement_total_debits,
    judge_reconciliation,
    parse_pdf_document,
    parse_pdf_to_rows_with_stats,
    parse_voice_expenses,
    transcribe_audio,
)

PdfParser = Callable[[bytes, str], ParsedPdfBatch]
VoiceParser = Callable[[bytes, str], list[ParsedVoiceExpense]]


def get_pdf_parser() -> PdfParser:
    def _parser(file: bytes, filename: str) -> ParsedPdfBatch:
        raw_result = parse_pdf_document(file=file, filename=filename)
        rows, skipped_malformed_rows = parse_pdf_to_rows_with_stats(raw_result)
        statement_total_debits = extract_statement_total_debits(raw_result)
        return ParsedPdfBatch(
            rows=rows,
            statement_total_debits=statement_total_debits,
            skipped_malformed_rows=skipped_malformed_rows,
        )

    return _parser


def get_voice_parser() -> VoiceParser:
    def _parser(file: bytes, filename: str) -> list[ParsedVoiceExpense]:
        transcript, detected_language = transcribe_audio(file=(filename, file))
        expenses = parse_voice_expenses(transcript, detected_language=detected_language)
        if isinstance(expenses, list):
            return expenses
        return [expenses]

    return _parser


def get_ai_judge() -> AiJudge:
    def _judge(row, candidates: list[Expense]) -> ReconcileVerdict:
        candidate_dicts = [
            {
                "id": str(c.id),
                "amount": c.amount,
                "description": c.description,
                "occurred_at": c.occurred_at.isoformat(),
                "category": c.category,
                "payment_mode": c.payment_mode,
                "status": c.status,
            }
            for c in candidates
        ]
        return judge_reconciliation(row, candidate_dicts)

    return _judge
