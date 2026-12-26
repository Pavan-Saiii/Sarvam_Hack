import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class PaymentMode(StrEnum):
    UPI = "upi"
    CASH = "cash"
    UNKNOWN = "unknown"


class ExpenseStatus(StrEnum):
    DRAFT = "draft"
    VERIFIED = "verified"
    NEEDS_REVIEW = "needs_review"


class TransactionType(StrEnum):
    EXPENSE = "expense"
    REIMBURSEMENT = "reimbursement"
    REFUND = "refund"
    TRANSFER = "transfer"
    INCOME = "income"
    IGNORED = "ignored"


class Expense(Base):
    __tablename__ = "expenses"
    __table_args__ = (
        Index(
            "ix_expenses_utr_id_active_unique",
            "utr_id",
            unique=True,
            postgresql_where=text("utr_id IS NOT NULL AND is_deleted = false"),
        ),
        Index(
            "ix_expenses_draft_match",
            "amount",
            "occurred_at",
            postgresql_where=text(
                "utr_id IS NULL AND is_deleted = false AND status = 'draft'"
            ),
        ),
    )

    # Core (5)
    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    category: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Reconciliation (5)
    utr_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    payment_mode: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=PaymentMode.UPI.value,
        server_default=PaymentMode.UPI.value,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=ExpenseStatus.DRAFT.value,
        server_default=ExpenseStatus.DRAFT.value,
    )
    is_deleted: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    # Splits & Types (3)
    transaction_type: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default=TransactionType.EXPENSE.value,
        server_default=TransactionType.EXPENSE.value,
    )
    is_split: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    parent_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("expenses.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )


class BudgetSettings(Base):
    __tablename__ = "budget_settings"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4
    )
    period: Mapped[str] = mapped_column(String(10), nullable=False, default="week")
    spend_limit: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("5000.00")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
