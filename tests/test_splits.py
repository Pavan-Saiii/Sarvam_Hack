from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.timezone import IST, ist_month_bounds
from app.db.models import Expense, ExpenseStatus, PaymentMode, TransactionType
from app.services.splits import calculate_net_spend, link_reimbursement


def test_split_bill_with_two_reimbursements_nets_accurately(
    db_session: Session,
) -> None:
    start_utc, end_utc = ist_month_bounds(2026, 12)

    dinner = Expense(
        amount=Decimal("1200.00"),
        occurred_at=datetime(2026, 12, 10, 20, 0, tzinfo=IST).astimezone(timezone.utc),
        description="Team dinner",
        category="Food",
        source="pdf_phonepe",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.VERIFIED.value,
        transaction_type=TransactionType.EXPENSE.value,
        is_split=True,
    )
    payback_1 = Expense(
        amount=Decimal("300.00"),
        occurred_at=datetime(2026, 12, 11, 10, 0, tzinfo=IST).astimezone(timezone.utc),
        description="Friend A UPI",
        source="pdf_phonepe",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.VERIFIED.value,
        transaction_type=TransactionType.INCOME.value,
    )
    payback_2 = Expense(
        amount=Decimal("300.00"),
        occurred_at=datetime(2026, 12, 12, 11, 0, tzinfo=IST).astimezone(timezone.utc),
        description="Friend B UPI",
        source="pdf_phonepe",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.VERIFIED.value,
        transaction_type=TransactionType.INCOME.value,
    )
    db_session.add_all([dinner, payback_1, payback_2])
    db_session.flush()

    link_reimbursement(db_session, dinner.id, payback_1.id)
    link_reimbursement(db_session, dinner.id, payback_2.id)

    summary = calculate_net_spend(db_session, start_utc, end_utc)

    assert summary.gross_spend == Decimal("1200.00")
    assert summary.total_reimbursed == Decimal("600.00")
    assert summary.net_spend == Decimal("600.00")
    assert summary.upi_total == Decimal("1200.00")
    assert summary.cash_total == Decimal("0.00")


def test_cross_month_reimbursement_nets_against_parent_month(
    db_session: Session,
) -> None:
    nov_start, nov_end = ist_month_bounds(2026, 11)
    dec_start, dec_end = ist_month_bounds(2026, 12)

    nov_trip = Expense(
        amount=Decimal("1000.00"),
        occurred_at=datetime(2026, 11, 30, 23, 30, tzinfo=IST).astimezone(timezone.utc),
        description="Cab split",
        source="pdf_phonepe",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.VERIFIED.value,
        transaction_type=TransactionType.EXPENSE.value,
        is_split=True,
    )
    dec_payback = Expense(
        amount=Decimal("500.00"),
        occurred_at=datetime(2026, 12, 2, 9, 0, tzinfo=IST).astimezone(timezone.utc),
        description="Cab payback",
        source="pdf_phonepe",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.VERIFIED.value,
        transaction_type=TransactionType.INCOME.value,
    )
    dec_chai = Expense(
        amount=Decimal("40.00"),
        occurred_at=datetime(2026, 12, 2, 10, 0, tzinfo=IST).astimezone(timezone.utc),
        description="Cash chai",
        source="voice",
        payment_mode=PaymentMode.CASH.value,
        status=ExpenseStatus.DRAFT.value,
        transaction_type=TransactionType.EXPENSE.value,
    )
    db_session.add_all([nov_trip, dec_payback, dec_chai])
    db_session.flush()

    link_reimbursement(db_session, nov_trip.id, dec_payback.id)

    nov_summary = calculate_net_spend(db_session, nov_start, nov_end)
    dec_summary = calculate_net_spend(db_session, dec_start, dec_end)

    assert nov_summary.gross_spend == Decimal("1000.00")
    assert nov_summary.total_reimbursed == Decimal("500.00")
    assert nov_summary.net_spend == Decimal("500.00")

    # Linked payback from Dec must not double-subtract from Dec spend
    assert dec_summary.gross_spend == Decimal("40.00")
    assert dec_summary.total_reimbursed == Decimal("0.00")
    assert dec_summary.net_spend == Decimal("40.00")
    assert dec_summary.cash_total == Decimal("40.00")


def test_transfer_income_ignored_and_deleted_rows_are_excluded(
    db_session: Session,
) -> None:
    start_utc, end_utc = ist_month_bounds(2026, 10)
    ts = datetime(2026, 10, 15, 12, 0, tzinfo=IST).astimezone(timezone.utc)

    rows = [
        Expense(
            amount=Decimal("150.50"),
            occurred_at=ts,
            description="Lunch",
            source="voice",
            payment_mode=PaymentMode.UPI.value,
            status=ExpenseStatus.VERIFIED.value,
            transaction_type=TransactionType.EXPENSE.value,
        ),
        Expense(
            amount=Decimal("5000.00"),
            occurred_at=ts,
            description="Self transfer",
            source="pdf_phonepe",
            payment_mode=PaymentMode.UPI.value,
            status=ExpenseStatus.VERIFIED.value,
            transaction_type=TransactionType.TRANSFER.value,
        ),
        Expense(
            amount=Decimal("1.00"),
            occurred_at=ts,
            description="Mandate verification",
            source="pdf_phonepe",
            payment_mode=PaymentMode.UPI.value,
            status=ExpenseStatus.VERIFIED.value,
            transaction_type=TransactionType.IGNORED.value,
        ),
        Expense(
            amount=Decimal("25000.00"),
            occurred_at=ts,
            description="Salary credit",
            source="pdf_bank",
            payment_mode=PaymentMode.UPI.value,
            status=ExpenseStatus.VERIFIED.value,
            transaction_type=TransactionType.INCOME.value,
        ),
        Expense(
            amount=Decimal("999.00"),
            occurred_at=ts,
            description="Soft deleted duplicate",
            source="voice",
            payment_mode=PaymentMode.UPI.value,
            status=ExpenseStatus.DRAFT.value,
            transaction_type=TransactionType.EXPENSE.value,
            is_deleted=True,
        ),
    ]
    db_session.add_all(rows)
    db_session.flush()

    summary = calculate_net_spend(db_session, start_utc, end_utc)

    assert summary.gross_spend == Decimal("150.50")
    assert summary.total_reimbursed == Decimal("0.00")
    assert summary.net_spend == Decimal("150.50")
    assert summary.upi_total == Decimal("150.50")
    assert summary.cash_total == Decimal("0.00")


def test_link_reimbursement_requires_split_parent(db_session: Session) -> None:
    ts = datetime(2026, 12, 15, 12, 0, tzinfo=IST).astimezone(timezone.utc)
    non_split = Expense(
        amount=Decimal("200.00"),
        occurred_at=ts,
        description="Solo coffee",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.VERIFIED.value,
        transaction_type=TransactionType.EXPENSE.value,
        is_split=False,
    )
    payback = Expense(
        amount=Decimal("100.00"),
        occurred_at=ts,
        description="Payback",
        source="pdf_phonepe",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.VERIFIED.value,
        transaction_type=TransactionType.INCOME.value,
    )
    db_session.add_all([non_split, payback])
    db_session.flush()

    with pytest.raises(ValueError, match="is_split=True"):
        link_reimbursement(db_session, non_split.id, payback.id)


def test_link_reimbursement_rejects_expense_split_and_self_rows(
    db_session: Session,
) -> None:
    ts = datetime(2026, 12, 15, 12, 0, tzinfo=IST).astimezone(timezone.utc)
    parent = Expense(
        amount=Decimal("600.00"),
        occurred_at=ts,
        description="Group lunch",
        source="pdf_phonepe",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.VERIFIED.value,
        transaction_type=TransactionType.EXPENSE.value,
        is_split=True,
    )
    other_expense = Expense(
        amount=Decimal("200.00"),
        occurred_at=ts,
        description="Another expense",
        source="pdf_phonepe",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.VERIFIED.value,
        transaction_type=TransactionType.EXPENSE.value,
        is_split=False,
    )
    split_income = Expense(
        amount=Decimal("200.00"),
        occurred_at=ts,
        description="Marked split erroneously",
        source="manual",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.VERIFIED.value,
        transaction_type=TransactionType.INCOME.value,
        is_split=True,
    )
    db_session.add_all([parent, other_expense, split_income])
    db_session.flush()

    with pytest.raises(ValueError, match="itself"):
        link_reimbursement(db_session, parent.id, parent.id)

    with pytest.raises(ValueError, match="paybacks"):
        link_reimbursement(db_session, parent.id, other_expense.id)

    with pytest.raises(ValueError, match="split expense"):
        link_reimbursement(db_session, parent.id, split_income.id)
