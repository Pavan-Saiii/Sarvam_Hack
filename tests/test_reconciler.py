from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Expense, ExpenseStatus, PaymentMode, TransactionType
from app.schemas.ingestion import ParsedPdfRow
from app.schemas.reconcile import ReconcileVerdict
from app.services.reconciler import reconcile_pdf_row


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def test_reuploading_identical_utr_skips_cleanly(db_session: Session) -> None:
    pdf_row = ParsedPdfRow(
        amount=Decimal("180.00"),
        occurred_at=_utc(2026, 12, 20, 10, 30),
        description="UBER TRIP",
        utr_id="UTR_DUP_001",
    )

    first = reconcile_pdf_row(db_session, pdf_row)
    second = reconcile_pdf_row(db_session, pdf_row)

    assert first.outcome == "inserted"
    assert first.expense is not None
    assert first.expense.status == ExpenseStatus.VERIFIED.value

    assert second.outcome == "skipped_duplicate"
    assert second.expense is not None
    assert second.expense.id == first.expense.id

    rows = db_session.scalars(
        select(Expense).where(Expense.utr_id == "UTR_DUP_001")
    ).all()
    assert len(rows) == 1


def test_single_draft_merges_in_place_and_preserves_user_fields(
    db_session: Session,
) -> None:
    draft = Expense(
        amount=Decimal("250.00"),
        occurred_at=_utc(2026, 12, 20, 7, 0),
        description="lunch with team",
        category="Food",
        utr_id=None,
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
        is_deleted=False,
        transaction_type=TransactionType.EXPENSE.value,
        is_split=True,
    )
    db_session.add(draft)
    db_session.flush()

    official_ts = _utc(2026, 12, 20, 7, 15)
    pdf_row = ParsedPdfRow(
        amount=Decimal("250.00"),
        occurred_at=official_ts,
        description="SWIGGY INSTAMART",
        utr_id="UTR_MERGE_001",
    )

    result = reconcile_pdf_row(db_session, pdf_row)

    assert result.outcome == "merged"
    assert result.expense is not None
    assert result.expense.id == draft.id
    assert result.expense.utr_id == "UTR_MERGE_001"
    assert result.expense.occurred_at == official_ts
    assert result.expense.status == ExpenseStatus.VERIFIED.value
    # User-authored metadata must be preserved
    assert result.expense.description == "lunch with team"
    assert result.expense.category == "Food"
    assert result.expense.is_split is True


def test_cash_draft_is_never_matched_against_upi_pdf_row(
    db_session: Session,
) -> None:
    cash_draft = Expense(
        amount=Decimal("40.00"),
        occurred_at=_utc(2026, 12, 20, 11, 0),
        description="chai cash",
        category="Snacks",
        utr_id=None,
        source="voice",
        payment_mode=PaymentMode.CASH.value,
        status=ExpenseStatus.DRAFT.value,
        is_deleted=False,
        transaction_type=TransactionType.EXPENSE.value,
        is_split=False,
    )
    db_session.add(cash_draft)
    db_session.flush()

    pdf_row = ParsedPdfRow(
        amount=Decimal("40.00"),
        occurred_at=_utc(2026, 12, 20, 11, 5),
        description="UPI CHAI POINT",
        utr_id="UTR_CASH_ISOLATION_001",
        payment_mode=PaymentMode.UPI,
    )

    result = reconcile_pdf_row(db_session, pdf_row)

    assert result.outcome == "inserted"
    assert result.expense is not None
    assert result.expense.id != cash_draft.id
    assert result.expense.status == ExpenseStatus.VERIFIED.value

    db_session.refresh(cash_draft)
    assert cash_draft.status == ExpenseStatus.DRAFT.value
    assert cash_draft.utr_id is None


def test_two_identical_drafts_trigger_layer2_ai_judge_high_confidence_merge(
    db_session: Session,
) -> None:
    draft_morning = Expense(
        amount=Decimal("40.00"),
        occurred_at=_utc(2026, 12, 20, 4, 0),
        description="morning chai",
        category="Snacks",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
    )
    draft_evening = Expense(
        amount=Decimal("40.00"),
        occurred_at=_utc(2026, 12, 20, 12, 0),
        description="evening coffee",
        category="Snacks",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
    )
    db_session.add_all([draft_morning, draft_evening])
    db_session.flush()

    called_with: list[int] = []

    def mock_ai_judge(
        row: ParsedPdfRow, candidates: list[Expense]
    ) -> ReconcileVerdict:
        called_with.append(len(candidates))
        return ReconcileVerdict(
            action="merge",
            matched_expense_id=str(draft_evening.id),
            confidence=0.95,
            reason="Timestamp and coffee shop match evening draft.",
        )

    pdf_row = ParsedPdfRow(
        amount=Decimal("40.00"),
        occurred_at=_utc(2026, 12, 20, 12, 3),
        description="CAFE COFFEE",
        utr_id="UTR_COLLISION_MERGE_001",
    )

    result = reconcile_pdf_row(db_session, pdf_row, ai_judge=mock_ai_judge)

    assert called_with == [2]
    assert result.outcome == "merged"
    assert result.expense is not None
    assert result.expense.id == draft_evening.id
    assert result.expense.description == "evening coffee"
    assert result.expense.status == ExpenseStatus.VERIFIED.value
    assert result.expense.utr_id == "UTR_COLLISION_MERGE_001"

    db_session.refresh(draft_morning)
    assert draft_morning.status == ExpenseStatus.DRAFT.value
    assert draft_morning.utr_id is None


def test_low_confidence_verdict_lands_in_needs_review_without_mutating_drafts(
    db_session: Session,
) -> None:
    draft_1 = Expense(
        amount=Decimal("40.00"),
        occurred_at=_utc(2026, 12, 20, 8, 0),
        description="tea",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
    )
    draft_2 = Expense(
        amount=Decimal("40.00"),
        occurred_at=_utc(2026, 12, 20, 9, 0),
        description="snacks",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
    )
    db_session.add_all([draft_1, draft_2])
    db_session.flush()

    def low_conf_judge(
        row: ParsedPdfRow, candidates: list[Expense]
    ) -> ReconcileVerdict:
        return ReconcileVerdict(
            action="merge",
            matched_expense_id=str(draft_1.id),
            confidence=0.72,
            reason="Ambiguous merchant name.",
        )

    pdf_row = ParsedPdfRow(
        amount=Decimal("40.00"),
        occurred_at=_utc(2026, 12, 20, 8, 30),
        description="PAYTM MERCHANT",
        utr_id="UTR_LOW_CONF_001",
    )

    result = reconcile_pdf_row(db_session, pdf_row, ai_judge=low_conf_judge)

    assert result.outcome == "needs_review"
    assert result.expense is not None
    assert result.expense.status == ExpenseStatus.NEEDS_REVIEW.value
    assert result.expense.utr_id == "UTR_LOW_CONF_001"
    assert set(result.candidate_ids) == {draft_1.id, draft_2.id}

    db_session.refresh(draft_1)
    db_session.refresh(draft_2)
    assert draft_1.status == ExpenseStatus.DRAFT.value
    assert draft_1.utr_id is None
    assert draft_2.status == ExpenseStatus.DRAFT.value
    assert draft_2.utr_id is None


def test_draft_outside_24h_window_is_not_matched(db_session: Session) -> None:
    old_draft = Expense(
        amount=Decimal("120.00"),
        occurred_at=_utc(2026, 12, 18, 10, 0),
        description="auto",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
    )
    db_session.add(old_draft)
    db_session.flush()

    pdf_row = ParsedPdfRow(
        amount=Decimal("120.00"),
        occurred_at=old_draft.occurred_at + timedelta(hours=25),
        description="RAPIDO",
        utr_id="UTR_OUTSIDE_WINDOW_001",
    )

    result = reconcile_pdf_row(db_session, pdf_row)

    assert result.outcome == "inserted"
    assert result.expense is not None
    assert result.expense.id != old_draft.id
    db_session.refresh(old_draft)
    assert old_draft.status == ExpenseStatus.DRAFT.value

    # --- Additional edge-case coverage ---


def test_soft_deleted_draft_is_ignored_during_reconciliation(
    db_session: Session,
) -> None:
    deleted_draft = Expense(
        amount=Decimal("150.00"),
        occurred_at=_utc(2026, 12, 20, 10, 0),
        description="deleted draft",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
        is_deleted=True,
    )
    db_session.add(deleted_draft)
    db_session.flush()

    pdf_row = ParsedPdfRow(
        amount=Decimal("150.00"),
        occurred_at=_utc(2026, 12, 20, 10, 10),
        description="MERCHANT UPI",
        utr_id="UTR_DELETED_DRAFT_001",
    )

    result = reconcile_pdf_row(db_session, pdf_row)

    assert result.outcome == "inserted"
    assert result.expense is not None
    assert result.expense.id != deleted_draft.id


def test_already_verified_expense_is_never_rematched(
    db_session: Session,
) -> None:
    verified = Expense(
        amount=Decimal("300.00"),
        occurred_at=_utc(2026, 12, 20, 12, 0),
        description="already verified",
        source="pdf_phonepe",
        utr_id="UTR_EXISTING_VERIFIED",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.VERIFIED.value,
    )
    db_session.add(verified)
    db_session.flush()

    pdf_row = ParsedPdfRow(
        amount=Decimal("300.00"),
        occurred_at=_utc(2026, 12, 20, 12, 5),
        description="ANOTHER PAYMENT",
        utr_id="UTR_SECOND_VERIFIED",
    )

    result = reconcile_pdf_row(db_session, pdf_row)

    assert result.outcome == "inserted"
    assert result.expense is not None
    assert result.expense.id != verified.id


def test_two_drafts_without_ai_judge_lands_in_needs_review(
    db_session: Session,
) -> None:
    d1 = Expense(
        amount=Decimal("50.00"),
        occurred_at=_utc(2026, 12, 20, 8, 0),
        description="tea 1",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
    )
    d2 = Expense(
        amount=Decimal("50.00"),
        occurred_at=_utc(2026, 12, 20, 9, 0),
        description="tea 2",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
    )
    db_session.add_all([d1, d2])
    db_session.flush()

    pdf_row = ParsedPdfRow(
        amount=Decimal("50.00"),
        occurred_at=_utc(2026, 12, 20, 8, 30),
        description="CHAI SHOP",
        utr_id="UTR_NO_JUDGE_001",
    )

    result = reconcile_pdf_row(db_session, pdf_row, ai_judge=None)

    assert result.outcome == "needs_review"
    assert result.expense is not None
    assert result.expense.status == ExpenseStatus.NEEDS_REVIEW.value


def test_credit_pdf_row_does_not_match_same_amount_debit_draft(
    db_session: Session,
) -> None:
    debit_draft = Expense(
        amount=Decimal("500.00"),
        occurred_at=_utc(2026, 12, 20, 10, 0),
        description="dinner split paid",
        category="Food",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
        transaction_type=TransactionType.EXPENSE.value,
    )
    db_session.add(debit_draft)
    db_session.flush()

    credit_pdf_row = ParsedPdfRow(
        amount=Decimal("500.00"),
        occurred_at=_utc(2026, 12, 20, 10, 15),
        description="Received from Friend A",
        utr_id="UTR_CREDIT_500",
        payment_mode=PaymentMode.UPI,
        transaction_type=TransactionType.INCOME,
    )

    result = reconcile_pdf_row(db_session, credit_pdf_row)

    assert result.outcome == "inserted"
    assert result.expense is not None
    assert result.expense.id != debit_draft.id
    assert result.expense.transaction_type == TransactionType.INCOME.value
    assert result.expense.status == ExpenseStatus.VERIFIED.value

    db_session.refresh(debit_draft)
    assert debit_draft.status == ExpenseStatus.DRAFT.value
    assert debit_draft.utr_id is None


def test_credit_pdf_row_matches_compatible_credit_side_draft(
    db_session: Session,
) -> None:
    debit_draft = Expense(
        amount=Decimal("300.00"),
        occurred_at=_utc(2026, 12, 20, 10, 0),
        description="unrelated debit",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
        transaction_type=TransactionType.EXPENSE.value,
    )
    reimb_draft = Expense(
        amount=Decimal("300.00"),
        occurred_at=_utc(2026, 12, 20, 10, 5),
        description="Rahul lunch payback",
        category="Food",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
        transaction_type=TransactionType.REIMBURSEMENT.value,
    )
    cash_refund_draft = Expense(
        amount=Decimal("300.00"),
        occurred_at=_utc(2026, 12, 20, 10, 5),
        description="Cash refund",
        source="voice",
        payment_mode=PaymentMode.CASH.value,
        status=ExpenseStatus.DRAFT.value,
        transaction_type=TransactionType.REFUND.value,
    )
    db_session.add_all([debit_draft, reimb_draft, cash_refund_draft])
    db_session.flush()

    credit_pdf_row = ParsedPdfRow(
        amount=Decimal("300.00"),
        occurred_at=_utc(2026, 12, 20, 10, 10),
        description="Received from Rahul",
        utr_id="UTR_CREDIT_REIMB_300",
        payment_mode=PaymentMode.UPI,
        transaction_type=TransactionType.INCOME,
    )

    result = reconcile_pdf_row(db_session, credit_pdf_row)

    assert result.outcome == "merged"
    assert result.expense is not None
    assert result.expense.id == reimb_draft.id
    assert result.expense.status == ExpenseStatus.VERIFIED.value
    assert result.expense.utr_id == "UTR_CREDIT_REIMB_300"
    assert result.expense.transaction_type == TransactionType.REIMBURSEMENT.value
    assert result.expense.description == "Rahul lunch payback"

    db_session.refresh(debit_draft)
    db_session.refresh(cash_refund_draft)
    assert debit_draft.status == ExpenseStatus.DRAFT.value
    assert cash_refund_draft.status == ExpenseStatus.DRAFT.value
