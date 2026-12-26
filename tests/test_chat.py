import datetime
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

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
    with patch("app.api.routes.chat.transcribe_audio", return_value=("transcript", None)):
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


def test_nudges_failure(client: TestClient) -> None:
    with patch("app.api.routes.chat._get_or_create_budget", side_effect=SarvamAPIError("budget error")):
        resp = client.get("/chat/nudges")
    assert resp.status_code == 502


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
    assert resp.status_code == 500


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


def test_patch_budget_failure(client: TestClient) -> None:
    with patch("app.api.routes.chat._get_or_create_budget", side_effect=SarvamAPIError("budget error")):
        resp = client.patch(
            "/chat/settings/budget",
            json={"period": "month", "spend_limit": "10000.00"},
        )
    assert resp.status_code == 502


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
        assert data["status"] is None
        assert data["is_deleted"] is None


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