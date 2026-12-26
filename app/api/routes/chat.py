import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_ai_judge
from app.core.config import get_settings
from app.core.timezone import IST, now_utc, to_ist, to_utc
from app.db.models import BudgetSettings, Expense, ExpenseStatus, PaymentMode, TransactionType
from app.db.session import get_db
from app.schemas.chat import (
    BudgetPeriod,
    BudgetSnapshot,
    BudgetUpdate,
    BudgetSettings as BudgetSettingsModel,
    ChatNudgesResponse,
    ChatResponse,
    ChatSummaryResponse,
    CategoryTotal,
    NudgeAlert,
    TopExpense,
)
from app.services.sarvam import transcribe_audio
from app.services.sarvam.client import SarvamAPIError
from app.services.sarvam.llm_105b import LLMParseError, _LLM105BClient

router = APIRouter(prefix="/chat", tags=["chat"])


def _get_or_create_budget(db: Session) -> BudgetSettings:
    settings = db.scalars(select(BudgetSettings)).first()
    if settings is None:
        settings = BudgetSettings(
            period=BudgetPeriod.WEEK.value,
            spend_limit=Decimal("5000.00"),
        )
        db.add(settings)
        db.commit()
        db.refresh(settings)
    return settings


def _compute_period_bounds(period: BudgetPeriod, reference_date: date | None = None) -> tuple[datetime, datetime]:
    if period == BudgetPeriod.WEEK:
        end = now_utc()
        start = end - timedelta(days=7)
    else:
        ref = reference_date or to_ist(now_utc()).date()
        start_ist = datetime(ref.year, ref.month, 1, 0, 0, 0, tzinfo=IST)
        if ref.month == 12:
            end_ist = datetime(ref.year + 1, 1, 1, 0, 0, 0, tzinfo=IST)
        else:
            end_ist = datetime(ref.year, ref.month + 1, 1, 0, 0, 0, tzinfo=IST)
        start = to_utc(start_ist)
        end = to_utc(end_ist)
    return start, end


def _compute_context_snapshot(db: Session, period: BudgetPeriod) -> BudgetSnapshot:
    settings = _get_or_create_budget(db)
    start_utc, end_utc = _compute_period_bounds(period)

    spend_stmt = (
        select(func.coalesce(func.sum(Expense.amount), Decimal("0")))
        .where(
            Expense.is_deleted.is_(False),
            Expense.transaction_type == TransactionType.EXPENSE.value,
            Expense.occurred_at >= start_utc,
            Expense.occurred_at < end_utc,
        )
    )
    current_period_spend = db.scalar(spend_stmt) or Decimal("0.00")

    today_start_utc, today_end_utc = to_ist(now_utc()).date(), None  # placeholder; fixed below
    from app.core.timezone import ist_day_bounds
    today_start_utc, today_end_utc = ist_day_bounds(to_ist(now_utc()).date())

    today_stmt = (
        select(func.count(Expense.id))
        .where(
            Expense.is_deleted.is_(False),
            Expense.occurred_at >= today_start_utc,
            Expense.occurred_at < today_end_utc,
        )
    )
    today_logged_count = db.scalar(today_stmt) or 0

    draft_stmt = (
        select(func.count(Expense.id))
        .where(
            Expense.is_deleted.is_(False),
            Expense.status == ExpenseStatus.DRAFT.value,
        )
    )
    pending_draft_count = db.scalar(draft_stmt) or 0

    remaining_budget = (settings.spend_limit or Decimal("0.00")) - current_period_spend

    return BudgetSnapshot(
        period=period,
        spend_limit=settings.spend_limit or Decimal("0.00"),
        current_period_spend=current_period_spend,
        remaining_budget=remaining_budget,
        today_logged_count=int(today_logged_count),
        pending_draft_count=int(pending_draft_count),
    )


def _build_chat_messages(
    user_message: str,
    transcript: str | None,
    snapshot: BudgetSnapshot,
) -> list[dict[str, str]]:
    context_lines = [
        f"Current period: {snapshot.period.value}",
        f"Spend limit: ₹{snapshot.spend_limit}",
        f"Current spend: ₹{snapshot.current_period_spend}",
        f"Remaining budget: ₹{snapshot.remaining_budget}",
        f"Today's logged expenses: {snapshot.today_logged_count}",
        f"Pending draft count: {snapshot.pending_draft_count}",
    ]
    if transcript:
        context_lines.append(f"Transcript: {transcript}")
    system_content = (
        "You are a personal finance assistant for an expense tracker. "
        "Answer the user's question using the provided context. "
        "You may also perform actions on drafted expenses. "
        "If you want to approve a draft expense, set action='approve_expense' and include expense_id. "
        "If you want to delete a draft expense, set action='delete_expense' and include expense_id. "
        "Return ONLY a JSON object with keys: reply (string), action (optional string), expense_id (optional UUID string), transcript (optional string), budget_snapshot (optional dict)."
    )
    messages = [
        {
            "role": "system",
            "content": system_content + "\nContext:\n" + "\n".join(context_lines),
        },
        {"role": "user", "content": user_message},
    ]
    return messages


def _validate_chat_output(raw: Any) -> ChatResponse:
    if not isinstance(raw, dict):
        raise LLMParseError("LLM returned non-dict output.")
    reply = str(raw.get("reply", "")).strip()
    if not reply:
        raise LLMParseError("LLM returned empty reply.")
    action = raw.get("action")
    action_taken = None
    if action:
        if action == "approve_expense" and "expense_id" in raw:
            action_taken = f"approved expense {raw['expense_id']}"
        elif action == "delete_expense" and "expense_id" in raw:
            action_taken = f"deleted expense {raw['expense_id']}"
        else:
            raise LLMParseError(f"Unknown or incomplete action: {action}")
    snapshot_data = raw.get("budget_snapshot")
    budget_snapshot: BudgetSnapshot | None = None
    if snapshot_data and isinstance(snapshot_data, dict):
        try:
            budget_snapshot = BudgetSnapshot(**snapshot_data)
        except Exception:
            pass
    return ChatResponse(
        reply=reply,
        transcript=raw.get("transcript"),
        action_taken=action_taken,
        budget_snapshot=budget_snapshot,
    )


@router.post("/chat", response_model=ChatResponse)
async def chat(
    message: str | None = Form(None),
    transcript: str | None = Form(None),
    audio: UploadFile | None = File(None),
    db: Session = Depends(get_db),
) -> ChatResponse:
    user_message = message or ""
    transcript = transcript or ""

    if audio:
        audio_bytes = await audio.read()
        if not audio_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded audio file is empty.",
            )
        try:
            result = await asyncio.to_thread(
                transcribe_audio, audio_bytes, audio.filename or "audio.wav"
            )
        except SarvamAPIError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Sarvam transcription failed: {exc}",
            ) from exc
        transcript = result[0]

    settings = _get_or_create_budget(db)
    snapshot = _compute_context_snapshot(db, settings.period)

    messages = _build_chat_messages(user_message, transcript, snapshot)

    client = _LLM105BClient()
    try:
        raw = await asyncio.to_thread(
            client._call, messages, model="sarvam-105b", temperature=0.2
        )
    except SarvamAPIError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Sarvam LLM call failed: {exc}",
        ) from exc
    except LLMParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"LLM output invalid: {exc}",
        ) from exc

    try:
        response = _validate_chat_output(raw)
    except LLMParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"LLM output validation failed: {exc}",
        ) from exc

    expense = None
    if response.action_taken:
        parts = response.action_taken.rsplit(" ", 1)
        action_type = parts[0] if parts else None
        expense_id_str = parts[1] if len(parts) > 1 else None
        if action_type == "approved expense" and expense_id_str:
            try:
                expense_id = UUID(expense_id_str)
            except ValueError:
                pass
            else:
                expense = db.get(Expense, expense_id)
                if expense and not expense.is_deleted:
                    expense.status = ExpenseStatus.VERIFIED.value
                    db.commit()
                    db.refresh(expense)
        elif action_type == "deleted expense" and expense_id_str:
            try:
                expense_id = UUID(expense_id_str)
            except ValueError:
                pass
            else:
                expense = db.get(Expense, expense_id)
                if expense and not expense.is_deleted:
                    expense.is_deleted = True
                    db.commit()
                    db.refresh(expense)

    response.status = expense.status if expense else None
    response.is_deleted = expense.is_deleted if expense else None
    return response


@router.get("/nudges", response_model=ChatNudgesResponse)
def get_nudges(db: Session = Depends(get_db)) -> ChatNudgesResponse:
    try:
        settings = _get_or_create_budget(db)
    except SarvamAPIError as exc:
        raise HTTPException(status_code=502, detail=f"Budget settings unavailable: {exc}") from exc
    start_utc, end_utc = _compute_period_bounds(settings.period)

    spend_stmt = (
        select(func.coalesce(func.sum(Expense.amount), Decimal("0")))
        .where(
            Expense.is_deleted.is_(False),
            Expense.transaction_type == TransactionType.EXPENSE.value,
            Expense.occurred_at >= start_utc,
            Expense.occurred_at < end_utc,
        )
    )
    current_spend = db.scalar(spend_stmt) or Decimal("0.00")

    from app.core.timezone import ist_day_bounds
    today_start_utc, today_end_utc = ist_day_bounds(to_ist(now_utc()).date())

    today_stmt = (
        select(func.count(Expense.id))
        .where(
            Expense.is_deleted.is_(False),
            Expense.occurred_at >= today_start_utc,
            Expense.occurred_at < today_end_utc,
        )
    )
    today_logged = db.scalar(today_stmt) or 0

    draft_stmt = (
        select(func.count(Expense.id))
        .where(
            Expense.is_deleted.is_(False),
            Expense.status == ExpenseStatus.DRAFT.value,
        )
    )
    pending_drafts = db.scalar(draft_stmt) or 0

    total_stmt = (
        select(func.count(Expense.id))
        .where(Expense.is_deleted.is_(False))
    )
    total_expenses = db.scalar(total_stmt) or 0

    alerts: list[NudgeAlert] = []
    if current_spend > (settings.spend_limit or Decimal("0.00")):
        alerts.append(
            NudgeAlert(
                priority=1,
                type="spend_limit_crossed",
                message=f"Spend limit crossed. Current: ₹{current_spend}, Limit: ₹{settings.spend_limit}",
            )
        )
    elif (settings.spend_limit or Decimal("0.00")) > 0 and current_spend / (settings.spend_limit or Decimal("0.01")) >= Decimal("0.80"):
        alerts.append(
            NudgeAlert(
                priority=2,
                type="approaching_limit",
                message=f"You have used 80% of your budget. Current: ₹{current_spend}, Limit: ₹{settings.spend_limit}",
            )
        )
    if pending_drafts > 0:
        alerts.append(
            NudgeAlert(
                priority=3,
                type="pending_drafts",
                message=f"{pending_drafts} draft expense(es) need review.",
            )
        )
    if today_logged == 0:
        alerts.append(
            NudgeAlert(
                priority=4,
                type="daily_tracking",
                message="You have not logged any expenses today.",
            )
        )
    if total_expenses == 0:
        alerts.append(
            NudgeAlert(
                priority=5,
                type="zero_data",
                message="No expenses found. Start by logging your first expense.",
            )
        )

    alerts.sort(key=lambda a: a.priority)
    return ChatNudgesResponse(alerts=alerts)


@router.get("/summary", response_model=ChatSummaryResponse)
async def get_summary(
    period: BudgetPeriod = Query(default=BudgetPeriod.MONTH),
    db: Session = Depends(get_db),
) -> ChatSummaryResponse:
    settings = _get_or_create_budget(db)
    start_utc, end_utc = _compute_period_bounds(period)

    category_expr = func.coalesce(Expense.category, "Uncategorized")
    category_stmt = (
        select(
            category_expr.label("category"),
            func.sum(Expense.amount).label("total"),
        )
        .where(
            Expense.is_deleted.is_(False),
            Expense.transaction_type == TransactionType.EXPENSE.value,
            Expense.occurred_at >= start_utc,
            Expense.occurred_at < end_utc,
        )
        .group_by(category_expr)
        .order_by(func.sum(Expense.amount).desc(), category_expr.asc())
    )
    category_rows = db.execute(category_stmt).all()
    category_totals = [
        CategoryTotal(category=row.category, total=Decimal(row.total).quantize(Decimal("0.01")))
        for row in category_rows
    ]

    top_stmt = (
        select(Expense.id, Expense.amount, Expense.description, Expense.occurred_at)
        .where(
            Expense.is_deleted.is_(False),
            Expense.transaction_type == TransactionType.EXPENSE.value,
            Expense.occurred_at >= start_utc,
            Expense.occurred_at < end_utc,
        )
        .order_by(Expense.amount.desc())
        .limit(5)
    )
    top_rows = db.execute(top_stmt).all()
    top_expenses = [
        TopExpense(
            id=row.id,
            amount=Decimal(row.amount),
            description=row.description,
            occurred_at=row.occurred_at,
        )
        for row in top_rows
    ]

    spend_stmt = (
        select(func.coalesce(func.sum(Expense.amount), Decimal("0")))
        .where(
            Expense.is_deleted.is_(False),
            Expense.transaction_type == TransactionType.EXPENSE.value,
            Expense.occurred_at >= start_utc,
            Expense.occurred_at < end_utc,
        )
    )
    current_spend = db.scalar(spend_stmt) or Decimal("0.00")
    budget_variance = (settings.spend_limit or Decimal("0.00")) - current_spend

    draft_stmt = (
        select(func.count(Expense.id))
        .where(
            Expense.is_deleted.is_(False),
            Expense.status == ExpenseStatus.DRAFT.value,
        )
    )
    pending_drafts = db.scalar(draft_stmt) or 0

    messages = [
        {
            "role": "system",
            "content": (
                "You are a finance review assistant. Given the following spend summary, "
                "return a concise review with three sections: what went right, what went wrong, and 1 actionable tip. "
                "Keep it under 100 words."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Period: {period.value}\n"
                f"Category totals: {[(c.category, str(c.total)) for c in category_totals]}\n"
                f"Top expenses: {[(t.description, str(t.amount)) for t in top_expenses]}\n"
                f"Budget variance: ₹{budget_variance}\n"
                f"Pending drafts: {pending_drafts}"
            ),
        },
    ]

    client = _LLM105BClient()
    try:
        raw = await asyncio.to_thread(
            client._call, messages, model="sarvam-105b", temperature=0.2
        )
    except SarvamAPIError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Sarvam LLM call failed: {exc}",
        ) from exc
    except LLMParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"LLM output invalid: {exc}",
        ) from exc

    try:
        if not isinstance(raw, dict) or "review" not in raw:
            raise LLMParseError("LLM review output missing 'review' field.")
    except LLMParseError as exc:
        raise HTTPException(status_code=500, detail=f"LLM output invalid: {exc}") from exc

    return ChatSummaryResponse(
        period=period,
        category_totals=category_totals,
        top_expenses=top_expenses,
        budget_variance=budget_variance,
        pending_drafts=int(pending_drafts),
        review=str(raw["review"]).strip(),
    )


@router.patch("/settings/budget", response_model=BudgetSettingsModel)
def update_budget_settings(
    payload: BudgetUpdate,
    db: Session = Depends(get_db),
) -> BudgetSettingsModel:
    try:
        settings = _get_or_create_budget(db)
    except SarvamAPIError as exc:
        raise HTTPException(status_code=502, detail=f"Budget settings unavailable: {exc}") from exc
    if payload.period is not None:
        settings.period = payload.period.value
    if payload.spend_limit is not None:
        settings.spend_limit = payload.spend_limit
    settings.updated_at = datetime.now(timezone.utc)
    settings = db.merge(settings)
    db.commit()
    db.refresh(settings)
    return settings
