from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

class ParsedPdfRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    amount: Decimal = Field(..., gt=Decimal("0"), max_digits=12, decimal_places=2)
    occurred_at: datetime
    description: str
    utr_id: str | None = Field(default=None, max_length=100)
    source: str = Field(default="pdf_phonepe", max_length=50)
    payment_mode: str = Field(..., pattern=r"^(upi|card|bank|unknown)$")
    transaction_type: str = Field(..., pattern=r"^(expense|income|transfer|refund|reimbursement)$")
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
    payment_mode: str = Field(..., pattern=r"^(upi|cash|card|unknown)$")
    is_split: bool = False
    transcript: str
    detected_language: str | None = None

    @field_validator("occurred_at")
    @classmethod
    def ensure_utc(cls, v: datetime | None) -> datetime | None:
        if v is not None and (v.tzinfo is None or v.utcoffset() is None):
            raise ValueError("occurred_at must be timezone-aware")
        if v is not None:
            return v.astimezone(timezone.utc)
        return v
