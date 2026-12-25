from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.db.models import ExpenseStatus, PaymentMode, TransactionType


def _ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("occurred_at must be timezone-aware")
    return value.astimezone(timezone.utc)


def _normalize_utr(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class ParsedPdfRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    amount: Decimal = Field(..., gt=Decimal("0"), max_digits=12, decimal_places=2)
    occurred_at: datetime
    description: str
    utr_id: str | None = Field(default=None, max_length=100)
    source: str = Field(default="pdf_phonepe", max_length=50)
    payment_mode: PaymentMode = PaymentMode.UPI
    transaction_type: TransactionType = TransactionType.EXPENSE
    raw_text: str | None = None
    @field_validator("occurred_at")
    @classmethod
    def ensure_utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware")
        return v.astimezone(timezone.utc)


class ParsedVoiceExpense(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    amount: Decimal = Field(..., gt=Decimal("0"), max_digits=12, decimal_places=2)
    occurred_at: datetime | None = None
    description: str
    category: str | None = Field(default=None, max_length=100)
    payment_mode: PaymentMode = PaymentMode.UPI
    is_split: bool = False
    transaction_type: TransactionType = TransactionType.EXPENSE
    transcript: str | None = None
    detected_language: str | None = None
    @field_validator("occurred_at")
    @classmethod
    def ensure_utc(cls, v: datetime | None) -> datetime | None:
        if v is not None and (v.tzinfo is None or v.utcoffset() is None):
            raise ValueError("occurred_at must be timezone-aware")
        if v is not None:
            return v.astimezone(timezone.utc)
        return v


class ExpenseCreate(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    amount: Decimal = Field(..., gt=Decimal("0"), max_digits=12, decimal_places=2)
    occurred_at: datetime
    description: str = ""
    payment_mode: PaymentMode = PaymentMode.UPI
    status: ExpenseStatus = ExpenseStatus.DRAFT
    transaction_type: TransactionType = TransactionType.EXPENSE
    category: str | None = None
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
    amount: Decimal | None = Field(default=None, gt=Decimal("0"), max_digits=12, decimal_places=2)
    category: str | None = Field(default=None, max_length=100)
    occurred_at: datetime | None = None
    description: str | None = None
    utr_id: str | None = None
    source: str | None = None
    payment_mode: PaymentMode | None = None
    status: ExpenseStatus | None = None
    transaction_type: TransactionType | None = None
    is_split: bool | None = None
    parent_transaction_id: UUID | None = None
    is_deleted: bool | None = None
    _validate_occurred_at = field_validator("occurred_at")(_ensure_utc)
    _validate_utr_id = field_validator("utr_id")(_normalize_utr)
