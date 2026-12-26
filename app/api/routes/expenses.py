import asyncio
from datetime import date
from typing import NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi import status as http_status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import VoiceParser, get_voice_parser
from app.core.timezone import ist_day_bounds, now_utc
from app.db.models import Expense, ExpenseStatus, PaymentMode, TransactionType
from app.db.session import get_db
from app.schemas.expense import ExpenseCreate, ExpenseResponse, ExpenseUpdate
from app.services.sarvam import LLMParseError, SarvamServiceError
from app.services.splits import link_reimbursement

router = APIRouter(prefix="/expenses", tags=["expenses"])

MAX_AUDIO_UPLOAD_BYTES = 15 * 1024 * 1024

_NON_NULLABLE_UPDATE_FIELDS = frozenset(
    {
        "amount",
        "occurred_at",
        "description",
        "source",
        "payment_mode",
        "status",
        "is_deleted",
        "transaction_type",
        "is_split",
    }
)
_ENUM_FIELDS = frozenset({"payment_mode", "status", "transaction_type"})


class LinkReimbursementRequest(BaseModel):
    reimbursement_id: UUID


def _raise_for_integrity_error(exc: IntegrityError) -> NoReturn:
    """Translate PostgreSQL integrity violations into accurate HTTP status codes."""
    orig = exc.orig
    pgcode = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    diag = getattr(orig, "diag", None)
    constraint_name = (getattr(diag, "constraint_name", None) or "").lower()
    err_text = str(orig or exc).lower()

    if (
        pgcode == "23505"
        or "ix_expenses_utr_id_active_unique" in constraint_name
        or "ix_expenses_utr_id_active_unique" in err_text
    ):
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail="An active expense with this utr_id already exists.",
        ) from exc

    if (
        pgcode == "23503"
        or "parent_transaction_id" in constraint_name
        or "parent_transaction_id" in err_text
    ):
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="Referenced parent_transaction_id does not exist.",
        ) from exc

    raise HTTPException(
        status_code=http_status.HTTP_400_BAD_REQUEST,
        detail="Database integrity constraint violated.",
    ) from exc


def _validate_parent_transaction(
    db: Session,
    parent_id: UUID,
    *,
    self_id: UUID | None = None,
) -> None:
    if self_id is not None and parent_id == self_id:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="An expense cannot reference itself as parent_transaction_id.",
        )
    parent = db.get(Expense, parent_id)
    if parent is None or parent.is_deleted:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="Referenced parent_transaction_id does not exist or is deleted.",
        )
    if not parent.is_split:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="Referenced parent_transaction_id must have is_split=True.",
        )
    if parent.transaction_type != TransactionType.EXPENSE.value:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="Referenced parent_transaction_id must have transaction_type='expense'.",
        )


def _validate_child_invariants(*, is_split: bool, transaction_type: str) -> None:
    if is_split:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="A split transaction cannot have a parent_transaction_id.",
        )
    if transaction_type == TransactionType.EXPENSE.value:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="An expense transaction cannot have a parent_transaction_id.",
        )


@router.post(
    "",
    status_code=http_status.HTTP_201_CREATED,
    response_model=ExpenseResponse,
)
def create_expense(
    payload: ExpenseCreate,
    db: Session = Depends(get_db),
) -> Expense:
    """Create a manual or draft expense entry."""
    if payload.parent_transaction_id is not None:
        _validate_child_invariants(
            is_split=payload.is_split,
            transaction_type=payload.transaction_type.value,
        )
        _validate_parent_transaction(db, payload.parent_transaction_id)

    expense = Expense(
        amount=payload.amount,
        occurred_at=payload.occurred_at,
        description=payload.description,
        category=payload.category,
        utr_id=payload.utr_id,
        source=payload.source,
        payment_mode=payload.payment_mode.value,
        status=payload.status.value,
        is_deleted=False,
        transaction_type=payload.transaction_type.value,
        is_split=payload.is_split,
        parent_transaction_id=payload.parent_transaction_id,
    )
    db.add(expense)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        _raise_for_integrity_error(exc)

    db.refresh(expense)
    return expense


@router.post(
    "/voice",
    status_code=http_status.HTTP_201_CREATED,
    response_model=list[ExpenseResponse],
)
async def create_expenses_from_voice(
    file: UploadFile = File(...),
    voice_parser: VoiceParser = Depends(get_voice_parser),
    db: Session = Depends(get_db),
) -> list[Expense]:
    """Parse an uploaded audio note into one or more draft expense entries."""
    audio_bytes = await file.read()
    if not audio_bytes:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="Uploaded audio file is empty.",
        )
    if len(audio_bytes) > MAX_AUDIO_UPLOAD_BYTES:
        raise HTTPException(
            status_code=http_status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Uploaded audio file exceeds the 15 MB limit.",
        )

    try:
        parsed_items = await asyncio.to_thread(
            voice_parser, audio_bytes, file.filename or "audio.wav"
        )
    except LLMParseError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Could not parse expense details from voice note: {exc}",
        ) from exc
    except SarvamServiceError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_502_BAD_GATEWAY,
            detail=f"Upstream Sarvam AI service error: {exc}",
        ) from exc

    expenses = [
        Expense(
            amount=item.amount,
            occurred_at=item.occurred_at or now_utc(),
            description=item.description,
            category=item.category,
            utr_id=None,
            source="voice",
            payment_mode=item.payment_mode.value,
            status=ExpenseStatus.DRAFT.value,
            is_deleted=False,
            transaction_type=item.transaction_type.value,
            is_split=item.is_split,
        )
        for item in parsed_items
    ]
    db.add_all(expenses)
    db.commit()
    for expense in expenses:
        db.refresh(expense)
    return expenses


@router.get("", response_model=list[ExpenseResponse])
def list_expenses(
    status: ExpenseStatus | None = Query(default=None),
    payment_mode: PaymentMode | None = Query(default=None),
    transaction_type: TransactionType | None = Query(default=None),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[Expense]:
    """List active expenses with optional status, mode, type, and IST date filters."""
    if start_date is not None and end_date is not None and end_date < start_date:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail="end_date must be greater than or equal to start_date.",
        )

    stmt = select(Expense).where(Expense.is_deleted.is_(False))
    if status is not None:
        stmt = stmt.where(Expense.status == status.value)
    if payment_mode is not None:
        stmt = stmt.where(Expense.payment_mode == payment_mode.value)
    if transaction_type is not None:
        stmt = stmt.where(Expense.transaction_type == transaction_type.value)
    if start_date is not None:
        start_utc, _ = ist_day_bounds(start_date)
        stmt = stmt.where(Expense.occurred_at >= start_utc)
    if end_date is not None:
        _, end_utc = ist_day_bounds(end_date)
        stmt = stmt.where(Expense.occurred_at < end_utc)

    stmt = stmt.order_by(Expense.occurred_at.desc())
    return list(db.scalars(stmt).all())


@router.patch("/{expense_id}", response_model=ExpenseResponse)
def update_expense(
    expense_id: UUID,
    payload: ExpenseUpdate,
    db: Session = Depends(get_db),
) -> Expense:
    """Partially update or soft-delete an active expense."""
    expense = db.get(Expense, expense_id)
    if expense is None or expense.is_deleted:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail=f"Expense {expense_id} not found.",
        )

    for field in payload.model_fields_set:
        if field in _NON_NULLABLE_UPDATE_FIELDS and getattr(payload, field) is None:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail=f"Field '{field}' cannot be null.",
            )

    effective_parent_id = (
        payload.parent_transaction_id
        if "parent_transaction_id" in payload.model_fields_set
        else expense.parent_transaction_id
    )
    effective_is_split = (
        bool(payload.is_split)
        if "is_split" in payload.model_fields_set
        else expense.is_split
    )
    effective_transaction_type = (
        payload.transaction_type.value
        if "transaction_type" in payload.model_fields_set
        and payload.transaction_type is not None
        else expense.transaction_type
    )

    if effective_parent_id is not None:
        _validate_child_invariants(
            is_split=effective_is_split,
            transaction_type=effective_transaction_type,
        )
        if "parent_transaction_id" in payload.model_fields_set:
            _validate_parent_transaction(
                db,
                effective_parent_id,
                self_id=expense.id,
            )

    if expense.is_split and not effective_is_split:
        has_active_children = db.scalar(
            select(Expense.id)
            .where(
                Expense.parent_transaction_id == expense.id,
                Expense.is_deleted.is_(False),
            )
            .limit(1)
        )
        if has_active_children is not None:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail="Cannot set is_split=False while active child transactions reference this expense.",
            )

    for field in payload.model_fields_set:
        value = getattr(payload, field)
        if field in _ENUM_FIELDS and value is not None:
            value = value.value
        setattr(expense, field, value)

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        _raise_for_integrity_error(exc)

    db.refresh(expense)
    return expense


@router.post(
    "/{expense_id}/link-reimbursement",
    response_model=ExpenseResponse,
)
def link_expense_reimbursement(
    expense_id: UUID,
    payload: LinkReimbursementRequest,
    db: Session = Depends(get_db),
) -> Expense:
    """Link an incoming reimbursement transaction to a split parent expense."""
    try:
        reimbursement = link_reimbursement(db, expense_id, payload.reimbursement_id)
    except ValueError as exc:
        message = str(exc)
        error_status = (
            http_status.HTTP_404_NOT_FOUND
            if "not found" in message.lower()
            else http_status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(status_code=error_status, detail=message) from exc

    db.commit()
    db.refresh(reimbursement)
    return reimbursement
