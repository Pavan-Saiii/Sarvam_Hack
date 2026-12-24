from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator

from app.db.models import PaymentMode, TransactionType
from app.schemas.expense import _ensure_utc, _normalize_utr


class ParsedPdfRow(BaseModel):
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
    amount: Decimal = Field(..., gt=Decimal("0"), max_digits=12, decimal_places=2)
    occurred_at: datetime | None = None
    description: str
    category: str | None = Field(default=None, max_length=100)
    payment_mode: PaymentMode = PaymentMode.UPI
    transaction_type: TransactionType = TransactionType.EXPENSE
    is_split: bool = False
    transcript: str | None = None

    _validate_occurred_at = field_validator("occurred_at")(_ensure_utc)
