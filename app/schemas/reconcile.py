from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ReconcileVerdict(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    action: Literal["merge", "insert", "ask_user"]
    matched_expense_id: UUID | None = None
    confidence: float = Field(..., ge=0.0, le=1.0)
    reason: str = Field(..., min_length=1)

    @model_validator(mode="after")
    def validate_merge_target(self) -> "ReconcileVerdict":
        if self.action == "merge" and self.matched_expense_id is None:
            raise ValueError("matched_expense_id is required when action is 'merge'")
        return self
