from collections.abc import Callable
from app.db.models import Expense
from app.schemas.ingestion import ParsedVoiceExpense
from app.schemas.reconcile import ReconcileVerdict
from app.services.pdf_ingestion import ParsedPdfBatch
from app.services.reconciler import AiJudge
from app.services.sarvam import parse_document, parse_pdf_to_rows, transcribe_audio, parse_voice_expense, judge_reconciliation

PdfParser = Callable[[bytes, str], ParsedPdfBatch]
VoiceParser = Callable[[bytes, str], list[ParsedVoiceExpense]]


def get_pdf_parser() -> PdfParser:
    def _parser(file: bytes, filename: str) -> ParsedPdfBatch:
        raw_result = parse_document(file=file)
        rows = parse_pdf_to_rows(raw_result)
        return ParsedPdfBatch(rows=rows)
    return _parser


def get_voice_parser() -> VoiceParser:
    def _parser(file: bytes, filename: str) -> list[ParsedVoiceExpense]:
        transcript, detected_language = transcribe_audio(file=file)
        expense = parse_voice_expense(transcript, detected_language=detected_language)
        return [expense]
    return _parser


def get_ai_judge() -> AiJudge:
    def _judge(row, candidates: list[Expense]) -> ReconcileVerdict:
        candidate_dicts = [
            {"id": c.id, "amount": c.amount, "status": c.status}
            for c in candidates
        ]
        return judge_reconciliation(row, candidate_dicts)
    return _judge
