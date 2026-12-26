from datetime import datetime, timezone
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.models import PaymentMode, TransactionType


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

    _validate_occurred_at = field_validator("occurred_at")(_ensure_utc)
    _validate_utr_id = field_validator("utr_id")(_normalize_utr)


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

    _validate_occurred_at = field_validator("occurred_at")(_ensure_utc)
