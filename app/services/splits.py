from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.core.timezone import to_utc
from app.db.models import Expense, PaymentMode, TransactionType

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


class NetSpendSummary(BaseModel):
    gross_spend: Decimal
    total_reimbursed: Decimal
    net_spend: Decimal
    upi_total: Decimal
    cash_total: Decimal
    unknown_total: Decimal


def _quantize(value: Decimal | None) -> Decimal:
    if value is None:
        return ZERO
    return Decimal(value).quantize(CENT)


_ALLOWED_PAYBACK_TYPES = frozenset(
    {
        TransactionType.INCOME.value,
        TransactionType.REIMBURSEMENT.value,
        TransactionType.REFUND.value,
    }
)


def link_reimbursement(
    db: Session,
    parent_id: UUID,
    reimbursement_id: UUID,
) -> Expense:
    """Link an incoming reimbursement row to its fronted split parent expense."""
    if parent_id == reimbursement_id:
        raise ValueError("A transaction cannot be linked to itself as a reimbursement")

    parent = db.get(Expense, parent_id)
    if parent is None or parent.is_deleted:
        raise ValueError(f"Active parent expense {parent_id} not found")
    if not parent.is_split:
        raise ValueError("Parent expense must be marked with is_split=True")
    if parent.transaction_type != TransactionType.EXPENSE.value:
        raise ValueError("Parent transaction must have transaction_type='expense'")

    reimbursement = db.get(Expense, reimbursement_id)
    if reimbursement is None or reimbursement.is_deleted:
        raise ValueError(f"Active reimbursement transaction {reimbursement_id} not found")
    if reimbursement.is_split:
        raise ValueError("A split expense cannot be linked as a reimbursement")
    if reimbursement.transaction_type not in _ALLOWED_PAYBACK_TYPES:
        raise ValueError(
            "Only income, reimbursement, or refund transactions can be linked as paybacks"
        )

    reimbursement.transaction_type = TransactionType.REIMBURSEMENT.value
    reimbursement.parent_transaction_id = parent.id
    db.flush()
    return reimbursement


def calculate_net_spend(
    db: Session,
    start_utc: datetime,
    end_utc: datetime,
) -> NetSpendSummary:
    """Compute exact Decimal net spend over half-open [start_utc, end_utc).

    - Includes active EXPENSE rows in [start_utc, end_utc) (excludes TRANSFER,
      INCOME, and IGNORED).
    - Subtracts active linked REIMBURSEMENT/REFUND rows whose parent EXPENSE
      occurred in [start_utc, end_utc), even if the payback arrived in a later month.
    - Subtracts active unlinked REIMBURSEMENT/REFUND rows occurring in [start_utc, end_utc).
    """
    start = to_utc(start_utc)
    end = to_utc(end_utc)
    if end < start:
        raise ValueError("end_utc must be greater than or equal to start_utc")

    expense_in_range = (
        Expense.is_deleted.is_(False),
        Expense.transaction_type == TransactionType.EXPENSE.value,
        Expense.occurred_at >= start,
        Expense.occurred_at < end,
    )

    gross_row = db.execute(
        select(
            func.coalesce(func.sum(Expense.amount), 0),
            func.coalesce(
                func.sum(
                    case(
                        (Expense.payment_mode == PaymentMode.UPI.value, Expense.amount),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (Expense.payment_mode == PaymentMode.CASH.value, Expense.amount),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            Expense.payment_mode == PaymentMode.UNKNOWN.value,
                            Expense.amount,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
        ).where(*expense_in_range)
    ).one()
    gross_spend, upi_total, cash_total, unknown_total = (
        _quantize(value) for value in gross_row
    )

    parent_ids_subquery = select(Expense.id).where(*expense_in_range)
    reimbursement_types = [
        TransactionType.REIMBURSEMENT.value,
        TransactionType.REFUND.value,
    ]

    linked_reimbursed = _quantize(
        db.scalar(
            select(func.coalesce(func.sum(Expense.amount), 0)).where(
                Expense.is_deleted.is_(False),
                Expense.transaction_type.in_(reimbursement_types),
                Expense.parent_transaction_id.in_(parent_ids_subquery),
            )
        )
    )

    unlinked_reimbursed = _quantize(
        db.scalar(
            select(func.coalesce(func.sum(Expense.amount), 0)).where(
                Expense.is_deleted.is_(False),
                Expense.transaction_type.in_(reimbursement_types),
                Expense.parent_transaction_id.is_(None),
                Expense.occurred_at >= start,
                Expense.occurred_at < end,
            )
        )
    )

    total_reimbursed = _quantize(linked_reimbursed + unlinked_reimbursed)
    net_spend = _quantize(gross_spend - total_reimbursed)

    return NetSpendSummary(
        gross_spend=gross_spend,
        total_reimbursed=total_reimbursed,
        net_spend=net_spend,
        upi_total=upi_total,
        cash_total=cash_total,
        unknown_total=unknown_total,
    )
