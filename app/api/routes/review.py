from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Expense, ExpenseStatus, PaymentMode
from app.db.session import get_db
from app.schemas.expense import ExpenseResponse
from app.services.reconciler import find_candidate_drafts

router = APIRouter(prefix="/review", tags=["review"])


class ReviewItemResponse(BaseModel):
    expense: ExpenseResponse
    candidates: list[ExpenseResponse]


class ReviewResolveRequest(BaseModel):
    action: Literal["merge", "keep_both"]
    target_draft_id: UUID | None = None


class ReviewResolveResponse(BaseModel):
    action: Literal["merge", "keep_both"]
    resolved_expense: ExpenseResponse
    merged_or_deleted_id: UUID | None = None
    verified_ids: list[UUID] = Field(default_factory=list)


@router.get("", response_model=list[ReviewItemResponse])
def list_review_items(
    db: Session = Depends(get_db),
) -> list[ReviewItemResponse]:
    """List active expenses awaiting Layer 3 review with candidate drafts."""
    stmt = (
        select(Expense)
        .where(
            Expense.is_deleted.is_(False),
            Expense.status == ExpenseStatus.NEEDS_REVIEW.value,
        )
        .order_by(Expense.occurred_at.desc())
    )
    review_rows = list(db.scalars(stmt).all())

    items: list[ReviewItemResponse] = []
    for row in review_rows:
        candidates = find_candidate_drafts(
            db, row.amount, row.occurred_at, row.transaction_type
        )
        items.append(
            ReviewItemResponse(
                expense=ExpenseResponse.model_validate(row),
                candidates=[
                    ExpenseResponse.model_validate(candidate)
                    for candidate in candidates
                ],
            )
        )
    return items


@router.post("/{review_id}/resolve", response_model=ReviewResolveResponse)
def resolve_review_item(
    review_id: UUID,
    payload: ReviewResolveRequest,
    db: Session = Depends(get_db),
) -> ReviewResolveResponse:
    """Resolve a Layer 3 needs_review expense via merge or keep_both."""
    review_row = db.get(Expense, review_id)
    if review_row is None or review_row.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Review expense not found.",
        )
    if review_row.status != ExpenseStatus.NEEDS_REVIEW.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Expense is not in needs_review status.",
        )

    if payload.action == "merge":
        if payload.target_draft_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="target_draft_id is required when action is 'merge'.",
            )

        draft = db.get(Expense, payload.target_draft_id)
        if draft is None or draft.is_deleted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Target draft expense not found or deleted.",
            )
        if draft.id == review_row.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot merge a review expense into itself.",
            )
        if (
            draft.status != ExpenseStatus.DRAFT.value
            or draft.utr_id is not None
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Target expense is not an unmatched draft.",
            )
        if draft.amount != review_row.amount:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Target draft amount does not match the review expense amount.",
            )
        if draft.transaction_type != review_row.transaction_type:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Target draft transaction_type does not match the review expense.",
            )
        if (
            review_row.payment_mode != PaymentMode.CASH.value
            and draft.payment_mode == PaymentMode.CASH.value
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot merge a non-cash review expense into a cash draft.",
            )

        # Save official PDF fields, soft-delete duplicate PDF row and flush FIRST
        # so the partial unique index on active utr_id is satisfied on update.
        pdf_utr = review_row.utr_id
        pdf_ts = review_row.occurred_at
        pdf_desc = review_row.description
        pdf_mode = review_row.payment_mode

        review_row.is_deleted = True
        db.flush()

        draft.utr_id = pdf_utr
        draft.occurred_at = pdf_ts
        draft.status = ExpenseStatus.VERIFIED.value
        draft.payment_mode = pdf_mode
        if not draft.description.strip():
            draft.description = pdf_desc

        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Duplicate UTR conflict while resolving review item.",
            ) from exc
        db.refresh(draft)

        return ReviewResolveResponse(
            action="merge",
            resolved_expense=ExpenseResponse.model_validate(draft),
            merged_or_deleted_id=review_row.id,
            verified_ids=[draft.id],
        )

    # action == "keep_both"
    draft: Expense | None = None
    if payload.target_draft_id is not None:
        if payload.target_draft_id == review_row.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="target_draft_id cannot match review_id.",
            )
        draft = db.get(Expense, payload.target_draft_id)
        if draft is None or draft.is_deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Target draft expense not found.",
            )
        if draft.status != ExpenseStatus.DRAFT.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Target expense is not a draft.",
            )

    review_row.status = ExpenseStatus.VERIFIED.value
    verified: list[Expense] = [review_row]
    if draft is not None:
        draft.status = ExpenseStatus.VERIFIED.value
        verified.append(draft)

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Integrity conflict while resolving review item.",
        ) from exc
    for expense in verified:
        db.refresh(expense)

    return ReviewResolveResponse(
        action="keep_both",
        resolved_expense=ExpenseResponse.model_validate(review_row),
        merged_or_deleted_id=None,
        verified_ids=[expense.id for expense in verified],
    )
