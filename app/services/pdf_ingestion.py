from collections.abc import Iterable
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.models import PaymentMode, TransactionType
from app.schemas.ingestion import ParsedPdfRow
from app.services.reconciler import AiJudge, reconcile_pdf_row

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
NOISE_MAX_AMOUNT = Decimal("2.00")
DEBIT_TYPES = frozenset(
    {
        TransactionType.EXPENSE,
        TransactionType.TRANSFER,
        TransactionType.IGNORED,
    }
)


class ParsedPdfBatch(BaseModel):
    """Structured output returned by a PDF parser before ingestion."""

    rows: list[ParsedPdfRow] = Field(default_factory=list)
    statement_total_debits: Decimal | None = None
    skipped_malformed_rows: int = Field(default=0, ge=0)


class PdfIngestionSummary(BaseModel):
    """Batch reconciliation counters and statement checksum verification."""

    total_rows: int
    inserted: int
    merged: int
    skipped: int
    needs_review: int
    ignored: int
    skipped_malformed_rows: int = 0
    parsed_debit_total: Decimal
    statement_total_debits: Decimal | None = None
    checksum_passed: bool
    discrepancy: Decimal
    needs_review_ids: list[UUID] = Field(default_factory=list)


def _quantize(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT)


def is_noise_row(row: ParsedPdfRow) -> bool:
    """Identify ₹1 / ₹2 UPI mandate or verification noise debits."""
    return (
        row.transaction_type == TransactionType.EXPENSE
        and row.payment_mode != PaymentMode.CASH
        and row.amount <= NOISE_MAX_AMOUNT
    )


def compute_debit_checksum(
    rows: Iterable[ParsedPdfRow],
    statement_total_debits: Decimal | None = None,
    *,
    skipped_malformed_rows: int = 0,
) -> tuple[Decimal, bool, Decimal]:
    """Sum all parsed debit rows and compare against optional statement total.

    Computes the debit sum before noise filtering because bank/UPI statements
    include ₹1 / ₹2 mandate verification debits in their printed totals.

    Returns:
        (parsed_debit_total, checksum_passed, discrepancy)
        where discrepancy = parsed_debit_total - statement_total_debits
        (Decimal('0.00') when statement_total_debits is None).
    """
    parsed_debit_total = ZERO
    for row in rows:
        if row.transaction_type in DEBIT_TYPES:
            parsed_debit_total += row.amount
    parsed_debit_total = _quantize(parsed_debit_total)

    if statement_total_debits is None:
        return parsed_debit_total, skipped_malformed_rows == 0, ZERO

    expected_total = _quantize(statement_total_debits)
    discrepancy = _quantize(parsed_debit_total - expected_total)
    checksum_passed = discrepancy == ZERO
    return parsed_debit_total, checksum_passed, discrepancy


def ingest_pdf_rows(
    db: Session,
    rows: list[ParsedPdfRow],
    *,
    statement_total_debits: Decimal | None = None,
    skipped_malformed_rows: int = 0,
    ai_judge: AiJudge | None = None,
) -> PdfIngestionSummary:
    """Filter noise rows, check statement debit math, and reconcile a PDF batch.

    Flushes changes to the active SQLAlchemy session without committing so
    callers control transaction boundaries.
    """
    parsed_debit_total, checksum_passed, discrepancy = compute_debit_checksum(
        rows,
        statement_total_debits,
        skipped_malformed_rows=skipped_malformed_rows,
    )
    expected_total = (
        _quantize(statement_total_debits)
        if statement_total_debits is not None
        else None
    )

    inserted = 0
    merged = 0
    skipped = 0
    needs_review = 0
    ignored = 0
    needs_review_ids: list[UUID] = []

    for row in rows:
        if row.transaction_type == TransactionType.IGNORED or is_noise_row(row):
            ignored += 1
            continue

        result = reconcile_pdf_row(db, row, ai_judge=ai_judge)
        if result.outcome == "inserted":
            inserted += 1
        elif result.outcome == "merged":
            merged += 1
        elif result.outcome == "skipped_duplicate":
            skipped += 1
        elif result.outcome == "needs_review":
            needs_review += 1
            if result.expense is not None:
                needs_review_ids.append(result.expense.id)

    return PdfIngestionSummary(
        total_rows=len(rows),
        inserted=inserted,
        merged=merged,
        skipped=skipped,
        needs_review=needs_review,
        ignored=ignored,
        skipped_malformed_rows=skipped_malformed_rows,
        parsed_debit_total=parsed_debit_total,
        statement_total_debits=expected_total,
        checksum_passed=checksum_passed,
        discrepancy=discrepancy,
        needs_review_ids=needs_review_ids,
    )
