import datetime
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.models import BudgetSettings
from app.main import app
from app.schemas.chat import BudgetPeriod
from app.services.sarvam.client import SarvamAPIError


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime.datetime:
    return datetime.datetime(year, month, day, hour, minute, tzinfo=datetime.timezone.utc)


_FIXED_NOW = _utc(2026, 12, 26, 12, 0)


def test_chat_post_happy_no_audio(client: TestClient) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        instance = MockClient.return_value
        instance._call.return_value = {
            "reply": "Hello",
            "budget_snapshot": {
                "period": "week",
                "spend_limit": "5000.00",
                "current_period_spend": "0.00",
                "remaining_budget": "5000.00",
                "today_logged_count": 0,
                "pending_draft_count": 0,
            },
        }
        resp = client.post("/chat/chat", data={"message": "What is my budget?"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["reply"] == "Hello"
        assert data["budget_snapshot"]["period"] == "week"


def test_chat_post_happy_with_audio(client: TestClient) -> None:
    with patch("app.api.routes.chat.transcribe_audio", return_value=("transcript", None)) as mock_transcribe:
        with patch("app.api.routes.chat._LLM105BClient") as MockClient:
            instance = MockClient.return_value
            instance._call.return_value = {
                "reply": "Hi",
                "transcript": "transcript",
                "budget_snapshot": {
                    "period": "week",
                    "spend_limit": "5000.00",
                    "current_period_spend": "0.00",
                    "remaining_budget": "5000.00",
                    "today_logged_count": 0,
                    "pending_draft_count": 0,
                },
            }
            resp = client.post(
                "/chat/chat",
                data={"message": "hi"},
                files={"audio": ("test.wav", b"audio", "audio/wav")},
            )
        mock_transcribe.assert_called_once_with(file=("test.wav", b"audio"))
        assert resp.status_code == 200
        data = resp.json()
        assert data["reply"] == "Hi"
        assert data["transcript"] == "transcript"


def test_chat_post_empty_db(client: TestClient) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        instance = MockClient.return_value
        instance._call.return_value = {
            "reply": "Empty",
            "budget_snapshot": {
                "period": "week",
                "spend_limit": "5000.00",
                "current_period_spend": "0.00",
                "remaining_budget": "5000.00",
                "today_logged_count": 0,
                "pending_draft_count": 0,
            },
        }
        resp = client.post("/chat/chat", data={"message": "empty"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["reply"] == "Empty"


def test_chat_post_action_approve(client: TestClient) -> None:
    draft_resp = client.post(
        "/expenses",
        json={
            "amount": "100.00",
            "occurred_at": _utc(2026, 12, 20, 10, 0).isoformat(),
            "description": "Draft expense",
            "category": "Test",
            "source": "manual",
            "payment_mode": "upi",
            "status": "draft",
            "transaction_type": "expense",
        },
    )
    assert draft_resp.status_code == 201
    draft_id = draft_resp.json()["id"]
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        instance = MockClient.return_value
        instance._call.return_value = {
            "reply": "Approved",
            "action": "approve_expense",
            "expense_id": str(draft_id),
            "budget_snapshot": {},
        }
        resp = client.post("/chat/chat", data={"message": "approve"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["action_taken"].startswith("approved expense ")
        assert data["status"] == "verified"


def test_chat_post_action_delete(client: TestClient) -> None:
    draft_resp = client.post(
        "/expenses",
        json={
            "amount": "100.00",
            "occurred_at": _utc(2026, 12, 20, 10, 0).isoformat(),
            "description": "Draft expense",
            "category": "Test",
            "source": "manual",
            "payment_mode": "upi",
            "status": "draft",
            "transaction_type": "expense",
        },
    )
    assert draft_resp.status_code == 201
    draft_id = draft_resp.json()["id"]
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        instance = MockClient.return_value
        instance._call.return_value = {
            "reply": "Deleted",
            "action": "delete_expense",
            "expense_id": str(draft_id),
            "budget_snapshot": {},
        }
        resp = client.post("/chat/chat", data={"message": "delete"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["action_taken"].startswith("deleted expense ")
        assert data["is_deleted"] is True


def test_chat_post_transcription_error(client: TestClient) -> None:
    with patch("app.api.routes.chat.transcribe_audio", side_effect=SarvamAPIError("transcription failed")):
        resp = client.post(
            "/chat/chat",
            data={"message": "hi"},
            files={"audio": ("test.wav", b"audio", "audio/wav")},
        )
    assert resp.status_code == 502


def test_chat_post_llm_api_error(client: TestClient) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        instance = MockClient.return_value
        instance._call.side_effect = SarvamAPIError("llm failed")
        resp = client.post("/chat/chat", data={"message": "hi"})
    assert resp.status_code == 502


def test_chat_post_bad_llm_output(client: TestClient) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        instance = MockClient.return_value
        instance._call.return_value = "not a json object"
        resp = client.post("/chat/chat", data={"message": "hi"})
    assert resp.status_code == 422


def test_nudges_empty_db(client: TestClient) -> None:
    resp = client.get("/chat/nudges")
    assert resp.status_code == 200
    data = resp.json()
    assert any(a["type"] == "zero_data" for a in data["alerts"])

def test_summary_empty_db(client: TestClient) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        instance = MockClient.return_value
        instance._call.return_value = {
            "review": "No data yet.",
        }
        resp = client.get("/chat/summary?period=week")
        assert resp.status_code == 200
        data = resp.json()
        assert data["category_totals"] == []
        assert data["top_expenses"] == []
        assert data["pending_drafts"] == 0
        assert data["review"] == "No data yet."


def test_summary_llm_api_error(client: TestClient) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        instance = MockClient.return_value
        instance._call.side_effect = SarvamAPIError("summary llm failed")
        resp = client.get("/chat/summary?period=week")
    assert resp.status_code == 502


def test_summary_bad_llm_output(client: TestClient) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        instance = MockClient.return_value
        instance._call.return_value = {"wrong": "field"}
        resp = client.get("/chat/summary?period=week")
    assert resp.status_code == 422


def test_patch_budget_settings(client: TestClient, db_session: Session) -> None:
    with patch("app.api.routes.chat._get_or_create_budget") as mock_func:
        bs = BudgetSettings(
            period=BudgetPeriod.WEEK.value,
            spend_limit=Decimal("5000.00"),
        )
        db_session.add(bs)
        db_session.commit()
        mock_func.return_value = bs
        resp = client.patch(
            "/chat/settings/budget",
            json={"period": "month", "spend_limit": "10000.00"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["period"] == "month"
        assert data["spend_limit"] == "10000.00"


def test_patch_budget_empty_db(client: TestClient, db_session: Session) -> None:
    with patch("app.api.routes.chat._get_or_create_budget") as mock_func:
        bs = BudgetSettings(
            period=BudgetPeriod.WEEK.value,
            spend_limit=Decimal("5000.00"),
        )
        db_session.add(bs)
        db_session.commit()
        mock_func.return_value = bs
        resp = client.patch(
            "/chat/settings/budget",
            json={"period": "month", "spend_limit": "10000.00"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["period"] == "month"
        assert data["spend_limit"] == "10000.00"

def test_patch_budget_invalid(client: TestClient) -> None:
    resp = client.patch(
        "/chat/settings/budget",
        json={"spend_limit": -1},
    )
    assert resp.status_code == 422


def test_nudges_happy(client: TestClient) -> None:
    client.post(
        "/expenses",
        json={
            "amount": "100.00",
            "occurred_at": _utc(2026, 12, 26, 12, 0).isoformat(),
            "description": "Draft expense",
            "category": "Test",
            "source": "manual",
            "payment_mode": "upi",
            "status": "draft",
            "transaction_type": "expense",
        },
    )
    with patch("app.api.routes.chat.now_utc", return_value=_FIXED_NOW):
        resp = client.get("/chat/nudges")
    assert resp.status_code == 200
    data = resp.json()
    assert any(a["type"] == "pending_drafts" for a in data["alerts"])


def test_summary_happy(client: TestClient) -> None:
    client.post(
        "/expenses",
        json={
            "amount": "1000.00",
            "occurred_at": _utc(2026, 12, 20, 10, 0).isoformat(),
            "description": "Groceries",
            "category": "Food",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "expense",
        },
    )
    with (
        patch("app.api.routes.chat.now_utc", return_value=_FIXED_NOW),
        patch("app.api.routes.chat._LLM105BClient") as MockClient,
    ):
        instance = MockClient.return_value
        instance._call.return_value = {
            "review": "Looks good.",
        }
        resp = client.get("/chat/summary?period=week")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["category_totals"]) > 0
    assert len(data["top_expenses"]) > 0
    assert data["pending_drafts"] == 0
# --- Additional edge-case coverage ---


def test_chat_post_empty_audio_returns_400(client: TestClient) -> None:
    resp = client.post(
        "/chat/chat",
        data={"message": "hi"},
        files={"audio": ("empty.wav", b"", "audio/wav")},
    )
    assert resp.status_code == 400


def test_chat_post_empty_llm_reply_returns_422(client: TestClient) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        MockClient.return_value._call.return_value = {"reply": "   "}
        resp = client.post("/chat/chat", data={"message": "hi"})
    assert resp.status_code == 422


def test_chat_post_unknown_action_returns_422(client: TestClient) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        MockClient.return_value._call.return_value = {
            "reply": "Doing something weird",
            "action": "nuke_db",
        }
        resp = client.post("/chat/chat", data={"message": "hi"})
    assert resp.status_code == 422


def test_chat_post_action_nonexistent_or_invalid_id(client: TestClient) -> None:
    for bad_id in (str(uuid4()), "not-a-uuid"):
        with patch("app.api.routes.chat._LLM105BClient") as MockClient:
            MockClient.return_value._call.return_value = {
                "reply": "Tried to approve",
                "action": "approve_expense",
                "expense_id": bad_id,
            }
            resp = client.post("/chat/chat", data={"message": "approve"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["action_taken"] is None
        assert data["status"] is None
        assert data["is_deleted"] is None
        assert data["reply"].startswith("Could not complete action:")
        assert "Tried to approve" not in data["reply"]


def test_chat_post_rejects_approve_and_delete_on_verified_expense(
    client: TestClient,
) -> None:
    verified_resp = client.post(
        "/expenses",
        json={
            "amount": "250.00",
            "occurred_at": _utc(2026, 12, 20, 10, 0).isoformat(),
            "description": "Already verified",
            "category": "Food",
            "source": "pdf_phonepe",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "expense",
        },
    )
    assert verified_resp.status_code == 201
    verified_id = verified_resp.json()["id"]

    for action in ("approve_expense", "delete_expense"):
        with patch("app.api.routes.chat._LLM105BClient") as MockClient:
            MockClient.return_value._call.return_value = {
                "reply": "Attempted action",
                "action": action,
                "expense_id": verified_id,
            }
            resp = client.post("/chat/chat", data={"message": action})
        assert resp.status_code == 200
        data = resp.json()
        assert data["action_taken"] is None
        assert data["status"] is None
        assert data["is_deleted"] is None
        assert data["reply"].startswith("Could not complete action:")
        assert "only draft expenses" in data["reply"]
        assert "Attempted action" not in data["reply"]

    listed = client.get("/expenses").json()
    matched = [item for item in listed if item["id"] == verified_id]
    assert len(matched) == 1
    assert matched[0]["status"] == "verified"
    assert matched[0]["is_deleted"] is False


def test_summary_uses_configured_budget_period_for_variance_and_json_prompt(
    client: TestClient, db_session: Session
) -> None:
    db_session.add(
        BudgetSettings(
            period=BudgetPeriod.WEEK.value,
            spend_limit=Decimal("1000.00"),
        )
    )
    db_session.commit()

    # Inside month (Dec 2026) but outside rolling 7-day window from Dec 26
    client.post(
        "/expenses",
        json={
            "amount": "400.00",
            "occurred_at": _utc(2026, 12, 5, 10, 0).isoformat(),
            "description": "Early month bill",
            "category": "Utilities",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "expense",
        },
    )
    # Inside both week and month
    client.post(
        "/expenses",
        json={
            "amount": "250.00",
            "occurred_at": _utc(2026, 12, 24, 10, 0).isoformat(),
            "description": "Recent dinner",
            "category": "Food",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "expense",
        },
    )

    with (
        patch("app.api.routes.chat.now_utc", return_value=_FIXED_NOW),
        patch("app.api.routes.chat._LLM105BClient") as MockClient,
    ):
        instance = MockClient.return_value
        instance._call.return_value = {"review": "Good control."}
        resp = client.get("/chat/summary?period=month")

    assert resp.status_code == 200
    data = resp.json()
    # Variance is against configured week limit (1000 - 250 = 750), not month (1000 - 650 = 350)
    assert Decimal(data["budget_variance"]) == Decimal("750.00")
    sent_messages = instance._call.call_args.args[0]
    assert '"review"' in sent_messages[0]["content"]
    assert "₹750.00" in sent_messages[1]["content"]


def test_budget_singleton_deterministic_ordering(
    client: TestClient, db_session: Session
) -> None:
    older = BudgetSettings(
        period=BudgetPeriod.MONTH.value,
        spend_limit=Decimal("2000.00"),
        created_at=_utc(2026, 12, 1, 0, 0),
        updated_at=_utc(2026, 12, 1, 0, 0),
    )
    newer = BudgetSettings(
        period=BudgetPeriod.WEEK.value,
        spend_limit=Decimal("9000.00"),
        created_at=_utc(2026, 12, 2, 0, 0),
        updated_at=_utc(2026, 12, 2, 0, 0),
    )
    db_session.add_all([newer, older])
    db_session.commit()

    resp = client.patch("/chat/settings/budget", json={})
    assert resp.status_code == 200
    data = resp.json()
    assert data["period"] == "month"
    assert Decimal(data["spend_limit"]) == Decimal("2000.00")


def test_nudges_limit_crossed_priority_order(client: TestClient) -> None:
    client.post(
        "/expenses",
        json={
            "amount": "5500.00",
            "occurred_at": _utc(2026, 12, 25, 10, 0).isoformat(),
            "description": "Big spend",
            "category": "Travel",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "expense",
        },
    )
    with patch("app.api.routes.chat.now_utc", return_value=_FIXED_NOW):
        resp = client.get("/chat/nudges")
    assert resp.status_code == 200
    types = [a["type"] for a in resp.json()["alerts"]]
    assert "spend_limit_crossed" in types
    assert "approaching_limit" not in types
    assert types[0] == "spend_limit_crossed"


def test_nudges_approaching_limit_80_percent(client: TestClient) -> None:
    client.post(
        "/expenses",
        json={
            "amount": "4000.00",
            "occurred_at": _utc(2026, 12, 25, 10, 0).isoformat(),
            "description": "80 percent spend",
            "category": "Shopping",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "expense",
        },
    )
    with patch("app.api.routes.chat.now_utc", return_value=_FIXED_NOW):
        resp = client.get("/chat/nudges")
    assert resp.status_code == 200
    types = [a["type"] for a in resp.json()["alerts"]]
    assert "approaching_limit" in types
    assert "spend_limit_crossed" not in types


def test_summary_month_period_and_invalid_period(client: TestClient) -> None:
    client.post(
        "/expenses",
        json={
            "amount": "750.00",
            "occurred_at": _utc(2026, 12, 10, 10, 0).isoformat(),
            "description": "Monthly bill",
            "category": "Utilities",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "expense",
        },
    )
    with (
        patch("app.api.routes.chat.now_utc", return_value=_FIXED_NOW),
        patch("app.api.routes.chat._LLM105BClient") as MockClient,
    ):
        MockClient.return_value._call.return_value = {"review": "Solid month."}
        resp = client.get("/chat/summary?period=month")
    assert resp.status_code == 200
    data = resp.json()
    assert data["period"] == "month"
    assert len(data["category_totals"]) == 1

    bad_resp = client.get("/chat/summary?period=year")
    assert bad_resp.status_code == 422


def test_patch_budget_partial_updates_without_mock(client: TestClient) -> None:
    resp1 = client.patch("/chat/settings/budget", json={"spend_limit": "8000.00"})
    assert resp1.status_code == 200
    assert resp1.json()["spend_limit"] == "8000.00"

    resp2 = client.patch("/chat/settings/budget", json={"period": "month"})
    assert resp2.status_code == 200
    data2 = resp2.json()
    assert data2["period"] == "month"
    assert data2["spend_limit"] == "8000.00"
def test_chat_post_injects_drafts_and_context_into_prompt(client: TestClient) -> None:
    draft_resp = client.post(
        "/expenses",
        json={
            "amount": "450.00",
            "occurred_at": _utc(2026, 12, 25, 10, 0).isoformat(),
            "description": "Coffee Beans",
            "category": "Food",
            "source": "manual",
            "payment_mode": "upi",
            "status": "draft",
            "transaction_type": "expense",
        },
    )
    assert draft_resp.status_code == 201
    draft_id = draft_resp.json()["id"]

    with (
        patch("app.api.routes.chat.now_utc", return_value=_FIXED_NOW),
        patch("app.api.routes.chat._LLM105BClient") as MockClient,
    ):
        instance = MockClient.return_value
        instance._call.return_value = {"reply": "Found your draft."}
        resp = client.post("/chat/chat", data={"message": "What drafts do I have?"})

    assert resp.status_code == 200
    sent_messages = instance._call.call_args.args[0]
    system_prompt = sent_messages[0]["content"]
    assert "Current date (IST): 2026-12-26 (Saturday)" in system_prompt
    assert f"Draft ID: {draft_id} | ₹450.00 | Coffee Beans | Food | 2026-12-25" in system_prompt
    assert "within budget limit" in system_prompt
    assert "Only return approve_expense or delete_expense using an exact Draft ID listed above." in system_prompt


def test_chat_post_empty_message_and_transcript_returns_400(client: TestClient) -> None:
    resp = client.post("/chat/chat", data={"message": "   "})
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Message or audio transcript is required."

    with patch("app.api.routes.chat.transcribe_audio", return_value=("   ", None)):
        resp_audio = client.post(
            "/chat/chat",
            files={"audio": ("silent.wav", b"audio", "audio/wav")},
        )
    assert resp_audio.status_code == 400
    assert resp_audio.json()["detail"] == "Message or audio transcript is required."


def test_chat_post_owns_transcript_and_budget_snapshot(client: TestClient) -> None:
    draft_resp = client.post(
        "/expenses",
        json={
            "amount": "150.00",
            "occurred_at": _utc(2026, 12, 25, 10, 0).isoformat(),
            "description": "Snack",
            "category": "Food",
            "source": "manual",
            "payment_mode": "upi",
            "status": "draft",
            "transaction_type": "expense",
        },
    )
    assert draft_resp.status_code == 201
    draft_id = draft_resp.json()["id"]

    with (
        patch("app.api.routes.chat.now_utc", return_value=_FIXED_NOW),
        patch("app.api.routes.chat.transcribe_audio", return_value=("Approve my snack", None)),
        patch("app.api.routes.chat._LLM105BClient") as MockClient,
    ):
        instance = MockClient.return_value
        instance._call.return_value = {
            "reply": "Approved your snack.",
            "action": "approve_expense",
            "expense_id": draft_id,
            "transcript": "spoofed transcript",
            "budget_snapshot": {
                "period": "month",
                "spend_limit": "99999.00",
                "current_period_spend": "0.00",
                "remaining_budget": "99999.00",
                "today_logged_count": 99,
                "pending_draft_count": 99,
            },
        }
        resp = client.post(
            "/chat/chat",
            files={"audio": ("voice.wav", b"audio", "audio/wav")},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["transcript"] == "Approve my snack"
    assert data["budget_snapshot"]["period"] == "week"
    assert data["budget_snapshot"]["pending_draft_count"] == 0
    assert Decimal(data["budget_snapshot"]["spend_limit"]) == Decimal("5000.00")
    sent_messages = instance._call.call_args.args[0]
    assert sent_messages[1] == {"role": "user", "content": "Approve my snack"}
def test_chat_post_action_update_budget_limit_only(client: TestClient) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        MockClient.return_value._call.return_value = {
            "reply": "Updated your budget limit.",
            "action": "update_budget",
            "spend_limit": "7500.00",
        }
        resp = client.post("/chat/chat", data={"message": "Set my limit to 7500"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["action_taken"] == "updated budget settings"
    assert data["budget_snapshot"]["period"] == "week"
    assert Decimal(data["budget_snapshot"]["spend_limit"]) == Decimal("7500.00")


def test_chat_post_action_update_budget_period_only(client: TestClient) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        MockClient.return_value._call.return_value = {
            "reply": "Switched to monthly budget.",
            "action": "update_budget",
            "period": "month",
        }
        resp = client.post("/chat/chat", data={"message": "Switch budget to month"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["action_taken"] == "updated budget settings"
    assert data["budget_snapshot"]["period"] == "month"
    assert Decimal(data["budget_snapshot"]["spend_limit"]) == Decimal("5000.00")


def test_chat_post_action_update_budget_both(client: TestClient) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        MockClient.return_value._call.return_value = {
            "reply": "Updated period and limit.",
            "action": "update_budget",
            "period": "month",
            "spend_limit": 12000,
        }
        resp = client.post(
            "/chat/chat",
            data={"message": "Set my monthly budget to 12000"},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["action_taken"] == "updated budget settings"
    assert data["budget_snapshot"]["period"] == "month"
    assert Decimal(data["budget_snapshot"]["spend_limit"]) == Decimal("12000.00")


@pytest.mark.parametrize(
    "bad_limit", [0, -500, "0", "-10.50", "0.001", "100000000000", True]
)
def test_chat_post_action_update_budget_invalid_limit(
    client: TestClient, bad_limit: int | str | bool
) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        MockClient.return_value._call.return_value = {
            "reply": "Budget updated successfully!",
            "action": "update_budget",
            "spend_limit": bad_limit,
        }
        resp = client.post("/chat/chat", data={"message": "Set limit"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["action_taken"] is None
    assert data["reply"].startswith("Could not complete action:")
    assert "Budget updated successfully!" not in data["reply"]
    assert Decimal(data["budget_snapshot"]["spend_limit"]) == Decimal("5000.00")


def test_chat_post_action_update_budget_invalid_period(client: TestClient) -> None:
    with patch("app.api.routes.chat._LLM105BClient") as MockClient:
        MockClient.return_value._call.return_value = {
            "reply": "Switched to yearly budget!",
            "action": "update_budget",
            "period": "year",
        }
        resp = client.post("/chat/chat", data={"message": "Switch to yearly"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["action_taken"] is None
    assert data["reply"].startswith("Could not complete action:")
    assert "Switched to yearly budget!" not in data["reply"]
    assert data["budget_snapshot"]["period"] == "week"
def test_chat_post_history_forwarded_filtered_and_capped(client: TestClient) -> None:
    fake_settings = SimpleNamespace(
        sarvam_chat_model="sarvam-chat-custom",
        sarvam_summary_model="sarvam-summary-custom",
        chat_history_max_turns=2,
        chat_max_draft_rows=15,
        chat_max_expense_rows=15,
    )
    history_payload = [
        {"role": "system", "content": "should be ignored"},
        {"role": "user", "content": "First question"},
        {"role": "assistant", "content": "First answer"},
        {"role": "user", "content": "   "},
        "not-a-dict",
        {"role": "user", "content": "Second question"},
        {"role": "assistant", "content": "Second answer"},
    ]
    with (
        patch("app.api.routes.chat.get_settings", return_value=fake_settings),
        patch("app.api.routes.chat._LLM105BClient") as MockClient,
    ):
        instance = MockClient.return_value
        instance._call.return_value = {"reply": "Got it."}
        resp = client.post(
            "/chat/chat",
            data={
                "message": "Follow-up question",
                "history": json.dumps(history_payload),
            },
        )

    assert resp.status_code == 200
    sent_messages = instance._call.call_args.args[0]
    assert sent_messages[0]["role"] == "system"
    assert sent_messages[1:-1] == [
        {"role": "user", "content": "Second question"},
        {"role": "assistant", "content": "Second answer"},
    ]
    assert sent_messages[-1] == {"role": "user", "content": "Follow-up question"}
    assert instance._call.call_args.kwargs["model"] == "sarvam-chat-custom"


@pytest.mark.parametrize("bad_history", ["{not valid json", '{"role": "user", "content": "hi"}'])
def test_chat_post_malformed_history_returns_400(client: TestClient, bad_history: str) -> None:
    resp = client.post(
        "/chat/chat",
        data={"message": "hi", "history": bad_history},
    )
    assert resp.status_code == 400


def test_chat_and_summary_use_settings_model_and_row_limits(client: TestClient) -> None:
    for i in range(3):
        client.post(
            "/expenses",
            json={
                "amount": f"{100 + i}.00",
                "occurred_at": _utc(2026, 12, 25, 10, i).isoformat(),
                "description": f"Draft item {i}",
                "category": "Food",
                "source": "manual",
                "payment_mode": "upi",
                "status": "draft",
                "transaction_type": "expense",
            },
        )
        client.post(
            "/expenses",
            json={
                "amount": f"{200 + i}.00",
                "occurred_at": _utc(2026, 12, 25, 11, i).isoformat(),
                "description": f"Expense item {i}",
                "category": "Travel",
                "source": "manual",
                "payment_mode": "upi",
                "status": "verified",
                "transaction_type": "expense",
            },
        )

    fake_settings = SimpleNamespace(
        sarvam_chat_model="custom-chat-model",
        sarvam_summary_model="custom-summary-model",
        chat_history_max_turns=6,
        chat_max_draft_rows=1,
        chat_max_expense_rows=2,
    )
    with (
        patch("app.api.routes.chat.now_utc", return_value=_FIXED_NOW),
        patch("app.api.routes.chat.get_settings", return_value=fake_settings),
        patch("app.api.routes.chat._LLM105BClient") as MockClient,
    ):
        instance = MockClient.return_value
        instance._call.return_value = {"reply": "Checked."}
        chat_resp = client.post("/chat/chat", data={"message": "List recent items"})

        assert chat_resp.status_code == 200
        assert instance._call.call_args.kwargs["model"] == "custom-chat-model"
        sys_prompt = instance._call.call_args.args[0][0]["content"]
        assert sys_prompt.count("Draft ID:") == 1
        assert "Expense item 2" in sys_prompt
        assert "Expense item 1" in sys_prompt
        assert "Expense item 0" not in sys_prompt

        instance._call.return_value = {"review": "All good."}
        summary_resp = client.get("/chat/summary?period=week")

        assert summary_resp.status_code == 200
        assert instance._call.call_args.kwargs["model"] == "custom-summary-model"


def test_chat_draft_budget_note_does_not_double_count_in_period_draft(
    client: TestClient,
) -> None:
    # Default limit is 5000.00/week.
    # In-period draft of 3000.00 is already inside current_period_spend (3000.00 <= 5000.00).
    in_period = client.post(
        "/expenses",
        json={
            "amount": "3000.00",
            "occurred_at": _utc(2026, 12, 25, 10, 0).isoformat(),
            "description": "In-period laptop bag",
            "category": "Shopping",
            "source": "manual",
            "payment_mode": "upi",
            "status": "draft",
            "transaction_type": "expense",
        },
    )
    # Out-of-period draft of 2500.00 is NOT inside current_period_spend (3000 + 2500 = 5500 > 5000).
    out_of_period = client.post(
        "/expenses",
        json={
            "amount": "2500.00",
            "occurred_at": _utc(2026, 12, 10, 10, 0).isoformat(),
            "description": "Older flight hold",
            "category": "Travel",
            "source": "manual",
            "payment_mode": "upi",
            "status": "draft",
            "transaction_type": "expense",
        },
    )
    assert in_period.status_code == 201
    assert out_of_period.status_code == 201

    with (
        patch("app.api.routes.chat.now_utc", return_value=_FIXED_NOW),
        patch("app.api.routes.chat._LLM105BClient") as MockClient,
    ):
        instance = MockClient.return_value
        instance._call.return_value = {"reply": "Checked drafts."}
        resp = client.post("/chat/chat", data={"message": "Check my drafts"})

    assert resp.status_code == 200
    sys_prompt = instance._call.call_args.args[0][0]["content"]
    assert f"Draft ID: {in_period.json()['id']}" in sys_prompt
    in_line = next(line for line in sys_prompt.splitlines() if in_period.json()["id"] in line)
    out_line = next(line for line in sys_prompt.splitlines() if out_of_period.json()["id"] in line)
    assert "(within budget limit)" in in_line
    assert "(would exceed budget limit)" in out_line


def test_chat_rejects_approve_and_delete_for_draft_outside_prompt_context(
    client: TestClient,
) -> None:
    older_draft = client.post(
        "/expenses",
        json={
            "amount": "120.00",
            "occurred_at": _utc(2026, 12, 24, 10, 0).isoformat(),
            "description": "Older draft",
            "category": "Food",
            "source": "manual",
            "payment_mode": "upi",
            "status": "draft",
            "transaction_type": "expense",
        },
    )
    newer_draft = client.post(
        "/expenses",
        json={
            "amount": "180.00",
            "occurred_at": _utc(2026, 12, 25, 10, 0).isoformat(),
            "description": "Newer draft",
            "category": "Food",
            "source": "manual",
            "payment_mode": "upi",
            "status": "draft",
            "transaction_type": "expense",
        },
    )
    assert older_draft.status_code == 201
    assert newer_draft.status_code == 201
    older_id = older_draft.json()["id"]

    fake_settings = SimpleNamespace(
        sarvam_chat_model="sarvam-105b",
        sarvam_summary_model="sarvam-105b",
        chat_history_max_turns=6,
        chat_max_draft_rows=1,
        chat_max_expense_rows=15,
    )
    for action in ("approve_expense", "delete_expense"):
        with (
            patch("app.api.routes.chat.now_utc", return_value=_FIXED_NOW),
            patch("app.api.routes.chat.get_settings", return_value=fake_settings),
            patch("app.api.routes.chat._LLM105BClient") as MockClient,
        ):
            MockClient.return_value._call.return_value = {
                "reply": "Done!",
                "action": action,
                "expense_id": older_id,
            }
            resp = client.post("/chat/chat", data={"message": action})

        assert resp.status_code == 200
        data = resp.json()
        assert data["action_taken"] is None
        assert data["status"] is None
        assert data["is_deleted"] is None
        assert data["reply"].startswith("Could not complete action:")
        assert "outside the current pending drafts context" in data["reply"]
        assert "Done!" not in data["reply"]

    listed = client.get("/expenses").json()
    matched = [item for item in listed if item["id"] == older_id]
    assert len(matched) == 1
    assert matched[0]["status"] == "draft"
    assert matched[0]["is_deleted"] is False