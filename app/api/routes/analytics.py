from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.timezone import ist_month_bounds, now_utc, to_ist
from app.db.models import Expense, ExpenseStatus, TransactionType
from app.db.session import get_db
from app.services.splits import calculate_net_spend

router = APIRouter(prefix="/analytics", tags=["analytics"])

_CENT = Decimal("0.01")


class CategorySpend(BaseModel):
    category: str
    total: Decimal


class AnalyticsSummaryResponse(BaseModel):
    year: int
    month: int
    gross_spend: Decimal
    total_reimbursed: Decimal
    net_spend: Decimal
    upi_total: Decimal
    cash_total: Decimal
    unknown_total: Decimal
    category_breakdown: list[CategorySpend]
    verified_through: datetime | None


@router.get("/summary", response_model=AnalyticsSummaryResponse)
def get_analytics_summary(
    year: int | None = Query(default=None, ge=2000, le=2100),
    month: int | None = Query(default=None, ge=1, le=12),
    db: Session = Depends(get_db),
) -> AnalyticsSummaryResponse:
    """Return monthly IST spend summary, category breakdown, and verified-through date."""
    current_ist = to_ist(now_utc())
    resolved_year = current_ist.year if year is None else year
    resolved_month = current_ist.month if month is None else month

    start_utc, end_utc = ist_month_bounds(resolved_year, resolved_month)
    net = calculate_net_spend(db, start_utc, end_utc)

    category_label = func.coalesce(Expense.category, "Uncategorized").label("category")
    category_total = func.sum(Expense.amount).label("total")
    category_stmt = (
        select(category_label, category_total)
        .where(
            Expense.is_deleted.is_(False),
            Expense.transaction_type == TransactionType.EXPENSE.value,
            Expense.occurred_at >= start_utc,
            Expense.occurred_at < end_utc,
        )
        .group_by(category_label)
        .order_by(category_total.desc(), category_label.asc())
    )
    category_breakdown = [
        CategorySpend(category=row.category, total=Decimal(row.total).quantize(_CENT))
        for row in db.execute(category_stmt).all()
    ]

    verified_through = db.scalar(
        select(func.max(Expense.occurred_at)).where(
            Expense.is_deleted.is_(False),
            Expense.status == ExpenseStatus.VERIFIED.value,
            Expense.utr_id.is_not(None),
        )
    )

    return AnalyticsSummaryResponse(
        year=resolved_year,
        month=resolved_month,
        gross_spend=net.gross_spend.quantize(_CENT),
        total_reimbursed=net.total_reimbursed.quantize(_CENT),
        net_spend=net.net_spend.quantize(_CENT),
        upi_total=net.upi_total.quantize(_CENT),
        cash_total=net.cash_total.quantize(_CENT),
        unknown_total=net.unknown_total.quantize(_CENT),
        category_breakdown=category_breakdown,
        verified_through=verified_through,
    )
