from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.models import ExpenseStatus, PaymentMode, TransactionType
from app.schemas.ingestion import (
    ParsedPdfRow,
    ParsedVoiceExpense,
    _ensure_utc,
    _normalize_utr,
)

__all__ = [
    "ExpenseCreate",
    "ExpenseResponse",
    "ExpenseUpdate",
    "ParsedPdfRow",
    "ParsedVoiceExpense",
]


class ExpenseCreate(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    amount: Decimal = Field(..., gt=Decimal("0"), max_digits=12, decimal_places=2)
    occurred_at: datetime
    description: str = ""
    payment_mode: PaymentMode = PaymentMode.UPI
    status: ExpenseStatus = ExpenseStatus.DRAFT
    transaction_type: TransactionType = TransactionType.EXPENSE
    category: str | None = Field(default=None, max_length=100)
    utr_id: str | None = Field(default=None, max_length=100)
    source: str = Field(default="manual", max_length=50)
    is_split: bool = False
    parent_transaction_id: UUID | None = None

    _validate_occurred_at = field_validator("occurred_at")(_ensure_utc)
    _validate_utr_id = field_validator("utr_id")(_normalize_utr)


class ExpenseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    amount: Decimal
    occurred_at: datetime
    description: str
    category: str | None = None
    utr_id: str | None = None
    source: str
    payment_mode: PaymentMode
    status: ExpenseStatus
    is_deleted: bool
    transaction_type: TransactionType
    is_split: bool
    parent_transaction_id: UUID | None = None


class ExpenseUpdate(BaseModel):
    model_config = ConfigDict()

    amount: Decimal | None = Field(
        default=None, gt=Decimal("0"), max_digits=12, decimal_places=2
    )
    category: str | None = Field(default=None, max_length=100)
    occurred_at: datetime | None = None
    description: str | None = None
    utr_id: str | None = Field(default=None, max_length=100)
    source: str | None = Field(default=None, max_length=50)
    payment_mode: PaymentMode | None = None
    status: ExpenseStatus | None = None
    transaction_type: TransactionType | None = None
    is_split: bool | None = None
    parent_transaction_id: UUID | None = None
    is_deleted: bool | None = None

    _validate_occurred_at = field_validator("occurred_at")(_ensure_utc)
    _validate_utr_id = field_validator("utr_id")(_normalize_utr)
