import asyncio
import json
from app.core.config import get_settings
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

#from app.api.deps import get_ai_judge
#from app.core.config import get_settings
from app.core.timezone import IST, ist_day_bounds, now_utc, to_ist, to_utc
from app.db.models import BudgetSettings, Expense, ExpenseStatus, TransactionType #removed PaymentMode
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


_BUDGET_SINGLETON_SELECT = (
    select(BudgetSettings)
    .order_by(BudgetSettings.created_at.asc(), BudgetSettings.id.asc())
    .limit(1)
)
_BUDGET_LOCK_KEY = 724_001


def _get_or_create_budget(db: Session) -> BudgetSettings:
    settings = db.scalars(_BUDGET_SINGLETON_SELECT).first()
    if settings is not None:
        return settings

    # Serialize first-time singleton creation across concurrent requests.
    db.execute(select(func.pg_advisory_xact_lock(_BUDGET_LOCK_KEY)))
    settings = db.scalars(_BUDGET_SINGLETON_SELECT).first()
    if settings is None:
        settings = BudgetSettings(
            period=BudgetPeriod.WEEK.value,
            spend_limit=Decimal("5000.00"),
        )
        db.add(settings)
        db.commit()
        db.refresh(settings)
    return settings
def _apply_budget_update(
    db: Session,
    settings: BudgetSettings,
    period: BudgetPeriod | None,
    spend_limit: Decimal | None,
) -> BudgetSettings:
    if period is not None:
        settings.period = period.value
    if spend_limit is not None:
        settings.spend_limit = spend_limit
    settings.updated_at = datetime.now(timezone.utc)
    settings = db.merge(settings)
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
def _sum_period_spend(db: Session, start_utc: datetime, end_utc: datetime) -> Decimal:
    stmt = (
        select(func.coalesce(func.sum(Expense.amount), Decimal("0")))
        .where(
            Expense.is_deleted.is_(False),
            Expense.transaction_type == TransactionType.EXPENSE.value,
            Expense.occurred_at >= start_utc,
            Expense.occurred_at < end_utc,
        )
    )
    return db.scalar(stmt) or Decimal("0.00")


def _count_pending_drafts(db: Session) -> int:
    stmt = (
        select(func.count(Expense.id))
        .where(
            Expense.is_deleted.is_(False),
            Expense.status == ExpenseStatus.DRAFT.value,
        )
    )
    return int(db.scalar(stmt) or 0)


def _count_today_logged(db: Session) -> int:
    today_start_utc, today_end_utc = ist_day_bounds(to_ist(now_utc()).date())
    stmt = (
        select(func.count(Expense.id))
        .where(
            Expense.is_deleted.is_(False),
            Expense.occurred_at >= today_start_utc,
            Expense.occurred_at < today_end_utc,
        )
    )
    return int(db.scalar(stmt) or 0)


def _get_category_totals(
    db: Session, start_utc: datetime, end_utc: datetime
) -> list[CategoryTotal]:
    category_expr = func.coalesce(Expense.category, "Uncategorized")
    stmt = (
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
    return [
        CategoryTotal(
            category=row.category,
            total=Decimal(row.total).quantize(Decimal("0.01")),
        )
        for row in db.execute(stmt).all()
    ]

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
    current_period_spend = _sum_period_spend(db, start_utc, end_utc)
    today_logged_count = _count_today_logged(db)
    pending_draft_count = _count_pending_drafts(db)
    current_period_spend = db.scalar(spend_stmt) or Decimal("0.00")

    today_start_utc, today_end_utc = ist_day_bounds(to_ist(now_utc()).date())

    today_stmt = (
        select(func.count(Expense.id))
        .where(
            Expense.is_deleted.is_(False),
            Expense.occurred_at >= today_start_utc,
            Expense.occurred_at < today_end_utc,
        )
    )

    draft_stmt = (
        select(func.count(Expense.id))
        .where(
            Expense.is_deleted.is_(False),
            Expense.status == ExpenseStatus.DRAFT.value,
        )
    )

    remaining_budget = (settings.spend_limit or Decimal("0.00")) - current_period_spend

    return BudgetSnapshot(
        period=period,
        spend_limit=settings.spend_limit or Decimal("0.00"),
        current_period_spend=current_period_spend,
        remaining_budget=remaining_budget,
        today_logged_count=int(today_logged_count),
        pending_draft_count=int(pending_draft_count),
    )

def _get_chat_context_details(
    db: Session,
    start_utc: datetime,
    end_utc: datetime,
    max_draft_rows: int = 15,
    max_expense_rows: int = 15,
) -> dict[str, Any]:
    draft_stmt = (
        select(
            Expense.id,
            Expense.amount,
            Expense.description,
            Expense.category,
            Expense.occurred_at,
            Expense.transaction_type,
        )
        .where(
            Expense.is_deleted.is_(False),
            Expense.status == ExpenseStatus.DRAFT.value,
        )
        .order_by(Expense.occurred_at.desc())
        .limit(max_draft_rows)
    )
    pending_drafts = db.execute(draft_stmt).all()
    category_totals = _get_category_totals(db, start_utc, end_utc)
    recent_stmt = (
        select(
            Expense.id,
            Expense.amount,
            Expense.description,
            Expense.category,
            Expense.status,
            Expense.occurred_at,
        )
        .where(
            Expense.is_deleted.is_(False),
            Expense.transaction_type == TransactionType.EXPENSE.value,
            Expense.occurred_at >= start_utc,
            Expense.occurred_at < end_utc,
        )
        .order_by(Expense.occurred_at.desc())
        .limit(max_expense_rows)
    )
    recent_expenses = db.execute(recent_stmt).all()

    return {
        "pending_drafts": pending_drafts,
        "category_totals": category_totals,
        "recent_expenses": recent_expenses,
        "period_bounds": (start_utc, end_utc),
    }

_MAX_HISTORY_MSG_CHARS = 2000


def _parse_chat_history(raw_history: str | None, max_turns: int) -> list[dict[str, str]]:
    if raw_history is None or not raw_history.strip():
        return []
    try:
        parsed = json.loads(raw_history)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid history JSON: {exc.msg}",
        ) from exc
    if not isinstance(parsed, list):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="history must be a JSON array of message objects.",
        )

    cleaned: list[dict[str, str]] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role in ("user", "assistant") and isinstance(content, str) and content.strip():
            cleaned.append(
                {
                    "role": role,
                    "content": content.strip()[:_MAX_HISTORY_MSG_CHARS],
                }
            )

    if max_turns <= 0:
        return []

    sliced = cleaned[-max_turns:]
    while sliced and sliced[0]["role"] == "assistant":
        sliced.pop(0)
    return sliced

def _build_chat_messages(
    user_message: str,
    transcript: str | None,
    snapshot: BudgetSnapshot,
    context_details: dict[str, Any] | None = None,
    history: list[dict[str,str]] | None = None,
) -> list[dict[str, str]]:
    details = context_details or {
        "pending_drafts": [],
        "category_totals": [],
        "recent_expenses": [],
    }
    now_ist = to_ist(now_utc())
    context_lines = [
        f"Current date (IST): {now_ist.strftime('%Y-%m-%d (%A)')}",
        f"Current period: {snapshot.period.value}",
        f"Spend limit: ₹{snapshot.spend_limit}",
        f"Current spend: ₹{snapshot.current_period_spend}",
        f"Remaining budget: ₹{snapshot.remaining_budget}",
        f"Today's logged expenses: {snapshot.today_logged_count}",
        f"Pending draft count: {snapshot.pending_draft_count}",
    ]
    if transcript:
        context_lines.append(f"Transcript: {transcript}")

    pending_drafts = details["pending_drafts"]
    period_bounds = details.get("period_bounds")
    context_lines.append("\nPending drafts:")
    if pending_drafts:
        for d in pending_drafts:
            ist_date = to_ist(d.occurred_at).strftime("%Y-%m-%d")
            category = d.category or "Uncategorized"
            is_expense = d.transaction_type == TransactionType.EXPENSE.value
            in_current_period = (
                period_bounds is not None
                and period_bounds[0] <= d.occurred_at < period_bounds[1]
            )
            # current_period_spend already includes in-period expense drafts.
            projected_spend = (
                snapshot.current_period_spend + Decimal(d.amount)
                if is_expense and not in_current_period
                else snapshot.current_period_spend
            )
            would_exceed = projected_spend > snapshot.spend_limit
            budget_note = "would exceed budget limit" if would_exceed else "within budget limit"
            context_lines.append(
                f"Draft ID: {d.id} | ₹{d.amount} | {d.description} | {category} | {ist_date} ({budget_note})"
            )
    else:
        context_lines.append("None")

    category_totals = details["category_totals"]
    context_lines.append("\nCategory totals (current period):")
    if category_totals:
        for c in category_totals:
            context_lines.append(f"- {c.category}: ₹{c.total}")
    else:
        context_lines.append("None")

    recent_expenses = details["recent_expenses"]
    context_lines.append("\nRecent expenses (current period):")
    if recent_expenses:
        for e in recent_expenses:
            ist_date = to_ist(e.occurred_at).strftime("%Y-%m-%d")
            category = e.category or "Uncategorized"
            context_lines.append(
                f"- ₹{e.amount} | {e.description} | {category} | {ist_date} | {e.status}"
            )
    else:
        context_lines.append("None")

    system_content = (
        "You are a personal finance assistant for an expense tracker. "
        "Answer the user's question using the provided context. "
        "You may also perform actions on drafted expenses or update budget settings. "
        "If you want to approve a draft expense, set action='approve_expense' and include expense_id. "
        "If you want to delete a draft expense, set action='delete_expense' and include expense_id. "
        "If you want to update budget settings, set action='update_budget' and include optional "
        "period ('week' or 'month') and/or optional spend_limit (number or numeric string > 0). "
        "Only return approve_expense or delete_expense using an exact Draft ID listed above. "
        "If the user's request is ambiguous (e.g., multiple drafts match), ask which one instead of guessing. "
        "Return ONLY a JSON object with keys: reply (string), action (optional string), "
        "expense_id (optional UUID string), period (optional 'week' or 'month'), "
        "spend_limit (optional positive number or numeric string)."
    )
    messages: list[dict[str, str]] = [
        {
            "role": "system",
            "content": system_content + "\nContext:\n" + "\n".join(context_lines),
        },
    ]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": user_message})
    return messages

def _validate_chat_output(
    raw: Any,
) -> tuple[ChatResponse, str | None, str | None, Any, Any]:
    if not isinstance(raw, dict):
        raise LLMParseError("LLM returned non-dict output.")
    reply = str(raw.get("reply", "")).strip()
    if not reply:
        raise LLMParseError("LLM returned empty reply.")
    action = raw.get("action")
    requested_action: str | None = None
    requested_expense_id: str | None = None
    requested_period: Any = None
    requested_spend_limit: Any = None
    if action:
        expense_id_val = raw.get("expense_id")
        if action in ("approve_expense", "delete_expense") and expense_id_val is not None:
            requested_action = action
            requested_expense_id = str(expense_id_val).strip()
            if not requested_expense_id:
                raise LLMParseError(f"Empty expense_id for action: {action}")
        elif action == "update_budget":
            period_val = raw.get("period")
            spend_limit_val = raw.get("spend_limit")
            if period_val is None and spend_limit_val is None:
                raise LLMParseError(
                    "update_budget action requires at least one of 'period' or 'spend_limit'."
                )
            requested_action = action
            requested_period = period_val
            requested_spend_limit = spend_limit_val
        else:
            raise LLMParseError(f"Unknown or incomplete action: {action}")
    response = ChatResponse(
        reply=reply,
        transcript=None,
        action_taken=None,
        budget_snapshot=None,
    )
    return (
        response,
        requested_action,
        requested_expense_id,
        requested_period,
        requested_spend_limit,
    )

@router.post("/chat", response_model=ChatResponse)
async def chat(
    message: str | None = Form(None),
    transcript: str | None = Form(None),
    history: str | None = Form(None),
    audio: UploadFile | None = File(None),
    db: Session = Depends(get_db),
) -> ChatResponse:
    app_settings = get_settings()
    parsed_history = _parse_chat_history(history, app_settings.chat_history_max_turns)
    user_message = message or ""
    transcript = transcript or ""

    if audio:
        audio_bytes = await audio.read()
        if not audio_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded audio file is empty.",
            )
        filename = audio.filename or "audio.wav"
        try:
            result = await asyncio.to_thread(
                transcribe_audio, file=(filename, audio_bytes)
            )
        except SarvamAPIError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Sarvam transcription failed: {exc}",
            ) from exc
        transcript = result[0]

    effective_user_message = (user_message or "").strip() or (transcript or "").strip()
    if not effective_user_message:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Message or audio transcript is required.",
        )

    settings = _get_or_create_budget(db)
    budget_period = BudgetPeriod(settings.period)
    snapshot = _compute_context_snapshot(db, budget_period)
    start_utc, end_utc = _compute_period_bounds(budget_period)
    context_details = _get_chat_context_details(
        db,
        start_utc,
        end_utc,
        max_draft_rows=app_settings.chat_max_draft_rows,
        max_expense_rows=app_settings.chat_max_expense_rows,
    )
    allowed_draft_ids = {d.id for d in context_details["pending_drafts"]}
    messages = _build_chat_messages(
        effective_user_message,
        transcript.strip() or None,
        snapshot,
        context_details,
        history=parsed_history
    )

    client = _LLM105BClient()
    try:
        raw = await asyncio.to_thread(
            client._call,
            messages,
            model=app_settings.sarvam_chat_model,
            temperature=0.2,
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
        (
            response,
            requested_action,
            requested_expense_id,
            requested_period,
            requested_spend_limit,
        ) = _validate_chat_output(raw)
    except LLMParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"LLM output validation failed: {exc}",
        ) from exc

    mutated_expense: Expense | None = None
    updated_budget = False
    if requested_action in ("approve_expense", "delete_expense") and requested_expense_id:
        verb = "approved" if requested_action == "approve_expense" else "deleted"
        try:
            expense_id = UUID(requested_expense_id)
        except ValueError:
            response.reply = (
                f"Could not complete action: invalid expense ID '{requested_expense_id}'."
            )
        else:
            target = db.get(Expense, expense_id)
            if target is None or target.is_deleted:
                response.reply = (
                    f"Could not complete action: expense {expense_id} was not found."
                )
            elif target.status != ExpenseStatus.DRAFT.value:
                response.reply = (
                    f"Could not complete action: only draft expenses can be {verb} "
                    f"(current status: {target.status})."
                )
            elif expense_id not in allowed_draft_ids:
                response.reply = (
                    f"Could not complete action: draft expense {expense_id} is outside "
                    "the current pending drafts context."
                )
            else:
                if requested_action == "approve_expense":
                    target.status = ExpenseStatus.VERIFIED.value
                else:
                    target.is_deleted = True
                db.commit()
                db.refresh(target)
                mutated_expense = target
                response.action_taken = f"{verb} expense {target.id}"
    elif requested_action == "update_budget":
        candidate_update: dict[str, Any] = {}
        validation_error: str | None = None

        if requested_period is not None:
            candidate_update["period"] = str(requested_period).strip().lower()

        if requested_spend_limit is not None:
            if isinstance(requested_spend_limit, bool):
                validation_error = (
                    f"invalid spend_limit '{requested_spend_limit}' (must be a number > 0)"
                )
            else:
                try:
                    candidate_update["spend_limit"] = Decimal(
                        str(requested_spend_limit).strip()
                    )
                except (InvalidOperation, ValueError):
                    validation_error = (
                        f"invalid spend_limit '{requested_spend_limit}' (must be a number > 0)"
                    )

        validated_update: BudgetUpdate | None = None
        if validation_error is None:
            try:
                validated_update = BudgetUpdate(**candidate_update)
            except ValidationError as exc:
                first_err = exc.errors()[0]
                loc = ".".join(str(part) for part in first_err.get("loc", ()))
                msg = first_err.get("msg", "invalid value")
                validation_error = f"invalid {loc} ({msg})" if loc else msg

        if validation_error is not None or validated_update is None:
            response.reply = f"Could not complete action: {validation_error}."
        else:
            settings = _apply_budget_update(
                db,
                settings,
                validated_update.period,
                validated_update.spend_limit,
            )
            budget_period = BudgetPeriod(settings.period)
            updated_budget = True
            response.action_taken = "updated budget settings"

    response.transcript = transcript.strip() or None
    response.budget_snapshot = (
        _compute_context_snapshot(db, budget_period)
        if (mutated_expense is not None or updated_budget)
        else snapshot
    )
    response.status = mutated_expense.status if mutated_expense else None
    response.is_deleted = mutated_expense.is_deleted if mutated_expense else None
    return response

@router.get("/nudges", response_model=ChatNudgesResponse)
def get_nudges(db: Session = Depends(get_db)) -> ChatNudgesResponse:
    settings = _get_or_create_budget(db)
    start_utc, end_utc = _compute_period_bounds(BudgetPeriod(settings.period))

    current_spend = _sum_period_spend(db, start_utc, end_utc)
    today_logged = _count_today_logged(db)
    pending_drafts = _count_pending_drafts(db)

   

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
    category_totals = _get_category_totals(db, start_utc, end_utc)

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
    current_spend = _sum_period_spend(db, start_utc, end_utc)

    budget_period = BudgetPeriod(settings.period)
    if period == budget_period:
        budget_spend = current_spend
    else:
        budget_start_utc, budget_end_utc = _compute_period_bounds(budget_period)
        budget_spend = _sum_period_spend(db, budget_start_utc, budget_end_utc)   

    budget_variance = (settings.spend_limit or Decimal("0.00")) - budget_spend
    pending_drafts = _count_pending_drafts(db)

    variance_line = (
        f"Budget variance: ₹{budget_variance}"
        if period == budget_period
        else (
            f"Budget variance (measured over configured {budget_period.value} limit "
            f"₹{settings.spend_limit}, spend ₹{budget_spend}): ₹{budget_variance}"
        )
    )

    messages = [
        {
            "role": "system",
            "content": (
                "You are a finance review assistant. Given the following spend summary, "
                'return ONLY a JSON object with a single key "review" whose value is a string '
                "containing three concise sections: what went right, what went wrong, and 1 actionable tip. "
                "Keep the review under 100 words."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Period: {period.value}\n"
                f"Period spend: ₹{current_spend}\n"
                f"Category totals: {[(c.category, str(c.total)) for c in category_totals]}\n"
                f"Top expenses: {[(t.description, str(t.amount)) for t in top_expenses]}\n"
                f"{variance_line}\n"
                f"Pending drafts: {pending_drafts}"
            ),
        },
    ]
    app_settings = get_settings()
    client = _LLM105BClient()
    try:
        raw = await asyncio.to_thread(
            client._call,
            messages,
            model=app_settings.sarvam_summary_model,
            temperature=0.2,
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
    if not isinstance(raw, dict) or "review" not in raw:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="LLM output invalid: LLM review output missing 'review' field.",
        )

    review_text = str(raw["review"]).strip()
    if not review_text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="LLM output invalid: LLM review output returned empty 'review'.",
        )

    return ChatSummaryResponse(
        period=period,
        category_totals=category_totals,
        top_expenses=top_expenses,
        budget_variance=budget_variance,
        pending_drafts=int(pending_drafts),
        review=review_text,
    )


@router.patch("/settings/budget", response_model=BudgetSettingsModel)
def update_budget_settings(
    payload: BudgetUpdate,
    db: Session = Depends(get_db),
) -> BudgetSettingsModel:
    settings = _get_or_create_budget(db)
    return _apply_budget_update(db, settings, payload.period, payload.spend_limit)

