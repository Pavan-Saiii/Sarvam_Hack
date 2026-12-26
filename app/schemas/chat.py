from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class BudgetPeriod(str, Enum):
    WEEK = "week"
    MONTH = "month"


class BudgetSnapshot(BaseModel):
    model_config = ConfigDict()
    period: BudgetPeriod
    spend_limit: Decimal
    current_period_spend: Decimal
    remaining_budget: Decimal
    today_logged_count: int
    pending_draft_count: int


class ChatRequest(BaseModel):
    model_config = ConfigDict()
    message: str
    transcript: str | None = None


class ChatResponse(BaseModel):
    model_config = ConfigDict()
    reply: str
    transcript: str | None = None
    action_taken: str | None = None
    budget_snapshot: BudgetSnapshot | None = None
    status: str | None = None
    is_deleted: bool | None = None


class NudgeAlert(BaseModel):
    model_config = ConfigDict()
    priority: int
    type: str
    message: str


class ChatNudgesResponse(BaseModel):
    model_config = ConfigDict()
    alerts: list[NudgeAlert]


class CategoryTotal(BaseModel):
    model_config = ConfigDict()
    category: str
    total: Decimal


class TopExpense(BaseModel):
    model_config = ConfigDict()
    id: UUID
    amount: Decimal
    description: str
    occurred_at: datetime


class ChatSummaryResponse(BaseModel):
    model_config = ConfigDict()
    period: BudgetPeriod
    category_totals: list[CategoryTotal]
    top_expenses: list[TopExpense]
    budget_variance: Decimal
    pending_drafts: int
    review: str


class BudgetSettings(BaseModel):
    model_config = ConfigDict()
    period: BudgetPeriod
    spend_limit: Decimal
    created_at: datetime
    updated_at: datetime


class BudgetUpdate(BaseModel):
    model_config = ConfigDict()
    period: BudgetPeriod | None = None
    spend_limit: Decimal | None = Field(
        default=None, gt=Decimal("0"), max_digits=12, decimal_places=2
    )
