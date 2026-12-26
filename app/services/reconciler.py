from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Expense, ExpenseStatus, PaymentMode, TransactionType
from app.schemas.ingestion import ParsedPdfRow
from app.schemas.reconcile import ReconcileVerdict

MATCH_WINDOW = timedelta(hours=24)
AUTO_RESOLVE_CONFIDENCE = 0.90
MAX_AI_CANDIDATES = 3
CREDIT_TYPES = frozenset(
    {
        TransactionType.INCOME.value,
        TransactionType.REIMBURSEMENT.value,
        TransactionType.REFUND.value,
    }
)

AiJudge = Callable[[ParsedPdfRow, list[Expense]], ReconcileVerdict]
ReconcileOutcome = Literal[
    "skipped_duplicate", "inserted", "merged", "needs_review"
]


@dataclass(slots=True)
class ReconcileResult:
    outcome: ReconcileOutcome
    expense: Expense | None
    candidate_ids: list[UUID] = field(default_factory=list)
    verdict: ReconcileVerdict | None = None


def _build_expense_from_pdf(
    row: ParsedPdfRow,
    status: ExpenseStatus,
) -> Expense:
    return Expense(
        amount=row.amount,
        occurred_at=row.occurred_at,
        description=row.description,
        category=None,
        utr_id=row.utr_id,
        source=row.source,
        payment_mode=row.payment_mode.value,
        status=status.value,
        is_deleted=False,
        transaction_type=row.transaction_type.value,
        is_split=False,
        parent_transaction_id=None,
    )


def _merge_into_draft(draft: Expense, row: ParsedPdfRow) -> Expense:
    """Attach official PDF verification fields while preserving user metadata."""
    draft.utr_id = row.utr_id
    draft.occurred_at = row.occurred_at
    draft.status = ExpenseStatus.VERIFIED.value
    draft.payment_mode = row.payment_mode.value
    if not draft.description.strip():
        draft.description = row.description
    return draft


def find_candidate_drafts(
    db: Session,
    amount: Decimal,
    occurred_at: datetime,
    transaction_type: str | TransactionType = TransactionType.EXPENSE,
) -> list[Expense]:
    """Find active UPI/unknown draft rows matching exact amount and compatible type within ±24h."""
    window_start = occurred_at - MATCH_WINDOW
    window_end = occurred_at + MATCH_WINDOW
    tx_type = (
        transaction_type.value
        if isinstance(transaction_type, TransactionType)
        else transaction_type
    )
    allowed_types = (
        tuple(CREDIT_TYPES)
        if tx_type == TransactionType.INCOME.value
        else (tx_type,)
    )

    stmt = select(Expense).where(
        Expense.utr_id.is_(None),
        Expense.is_deleted.is_(False),
        Expense.status == ExpenseStatus.DRAFT.value,
        Expense.payment_mode.in_(
            [PaymentMode.UPI.value, PaymentMode.UNKNOWN.value]
        ),
        Expense.transaction_type.in_(allowed_types),
        Expense.amount == amount,
        Expense.occurred_at >= window_start,
        Expense.occurred_at <= window_end,
    )
    candidates = list(db.scalars(stmt).all())
    candidates.sort(
        key=lambda exp: abs((exp.occurred_at - occurred_at).total_seconds())
    )
    return candidates


def _find_layer1_candidates(db: Session, row: ParsedPdfRow) -> list[Expense]:
    """Find active UPI/unknown draft rows matching a parsed PDF row."""
    return find_candidate_drafts(
        db,
        row.amount,
        row.occurred_at,
        row.transaction_type,
    )


def reconcile_pdf_row(
    db: Session,
    row: ParsedPdfRow,
    ai_judge: AiJudge | None = None,
) -> ReconcileResult:
    """Run 3-layer hybrid reconciliation for a single parsed PDF transaction row.

    Flushes changes to the active SQLAlchemy session without committing so
    callers (and transactional tests) control transaction boundaries.
    """
    # Step 1: UTR idempotency check (active rows only)
    if row.utr_id is not None:
        existing = db.scalar(
            select(Expense).where(
                Expense.utr_id == row.utr_id,
                Expense.is_deleted.is_(False),
            )
        )
        if existing is not None:
            return ReconcileResult(
                outcome="skipped_duplicate",
                expense=existing,
            )

    # Step 2: Layer 1 deterministic SQL candidate lookup
    candidates = _find_layer1_candidates(db, row)

    # Step 3a: No matching drafts -> insert verified PDF row
    if not candidates:
        expense = _build_expense_from_pdf(row, ExpenseStatus.VERIFIED)
        db.add(expense)
        db.flush()
        return ReconcileResult(outcome="inserted", expense=expense)

    # Step 3b: Single unambiguous match -> merge in-place, preserving user metadata
    if len(candidates) == 1:
        merged = _merge_into_draft(candidates[0], row)
        db.flush()
        return ReconcileResult(
            outcome="merged",
            expense=merged,
            candidate_ids=[merged.id],
        )

    # Step 3c: Collision (>1 candidate) -> Layer 2 AI Judge (max 3 closest candidates)
    shortlist = candidates[:MAX_AI_CANDIDATES]
    shortlist_by_id = {exp.id: exp for exp in shortlist}
    shortlist_ids = [exp.id for exp in shortlist]

    if ai_judge is None:
        verdict = ReconcileVerdict(
            action="ask_user",
            matched_expense_id=None,
            confidence=0.0,
            reason="Multiple candidate drafts matched; awaiting user confirmation.",
        )
    else:
        verdict = ai_judge(row, shortlist)

    # Step 4: Layer 2 / Layer 3 resolution
    target_id = verdict.matched_expense_id
    if (
        verdict.action == "merge"
        and verdict.confidence >= AUTO_RESOLVE_CONFIDENCE
        and target_id in shortlist_by_id
    ):
        target = shortlist_by_id[target_id]
        merged = _merge_into_draft(target, row)
        db.flush()
        return ReconcileResult(
            outcome="merged",
            expense=merged,
            candidate_ids=shortlist_ids,
            verdict=verdict,
        )

    if (
        verdict.action == "insert"
        and verdict.confidence >= AUTO_RESOLVE_CONFIDENCE
    ):
        expense = _build_expense_from_pdf(row, ExpenseStatus.VERIFIED)
        db.add(expense)
        db.flush()
        return ReconcileResult(
            outcome="inserted",
            expense=expense,
            candidate_ids=shortlist_ids,
            verdict=verdict,
        )

    # Low confidence, ask_user, or invalid target -> Layer 3 review queue
    needs_review = _build_expense_from_pdf(row, ExpenseStatus.NEEDS_REVIEW)
    db.add(needs_review)
    db.flush()
    return ReconcileResult(
        outcome="needs_review",
        expense=needs_review,
        candidate_ids=shortlist_ids,
        verdict=verdict,
    )
