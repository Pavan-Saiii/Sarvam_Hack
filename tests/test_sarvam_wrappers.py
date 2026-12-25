import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock, patch
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.schemas.expense import ParsedPdfRow, ParsedVoiceExpense
from app.schemas.reconcile import ReconcileVerdict
from app.services.sarvam import (
    parse_pdf_to_rows,
    transcribe_audio,
    parse_voice_expense,
    judge_reconciliation,
)


def test_parse_voice_expense_returns_decimal_and_utc():
    mock_client = MagicMock()
    mock_message = MagicMock()
    mock_message.content = (
        '{"amount": "150.00", "occurred_at": "2024-01-15T10:30:00+05:30", '
        '"description": "Lunch", "category": "Food", "payment_mode": "upi", '
        '"is_split": false, "transcript": "paid for lunch", "detected_language": "en"}'
    )
    mock_choice = MagicMock()
    mock_choice.message = mock_message
    mock_response = MagicMock()
    mock_response.choices = [mock_choice]
    mock_client.chat.completions.return_value = mock_response
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
        result = parse_voice_expense("paid for lunch")
    assert isinstance(result, ParsedVoiceExpense)
    assert isinstance(result.amount, Decimal)
    assert not isinstance(result.amount, float)
    assert result.occurred_at.tzinfo is not None
    assert result.occurred_at.utcoffset() is not None
    assert result.description == "Lunch"


def test_parse_voice_expense_normalizes_none_description_and_upi():
    mock_client = MagicMock()
    mock_message = MagicMock()
    # LLM returns description: None and payment_mode: "UPI" (uppercase)
    mock_message.content = (
        '{"amount": "75.00", "occurred_at": "2024-06-01T12:00:00+05:30", '
        '"description": null, "category": "Transport", "payment_mode": "UPI", '
        '"is_split": false, "transcript": "auto fare", "detected_language": "en"}'
    )
    mock_choice = MagicMock()
    mock_choice.message = mock_message
    mock_response = MagicMock()
    mock_response.choices = [mock_choice]
    mock_client.chat.completions.return_value = mock_response
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
        result = parse_voice_expense("auto fare")
    assert isinstance(result, ParsedVoiceExpense)
    assert result.description == "auto fare"
    assert result.payment_mode == "upi"
    assert result.category == "Transport"


def test_parse_voice_expense_handles_empty_occurred_at():
    mock_client = MagicMock()
    mock_message = MagicMock()
    mock_message.content = (
        '{"amount": "100.00", "occurred_at": "", '
        '"description": "Test", "category": "Test", "payment_mode": "upi", '
        '"is_split": false, "transcript": "test", "detected_language": "en"}'
    )
    mock_choice = MagicMock()
    mock_choice.message = mock_message
    mock_response = MagicMock()
    mock_response.choices = [mock_choice]
    mock_client.chat.completions.return_value = mock_response
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
        result = parse_voice_expense("test")
    assert isinstance(result, ParsedVoiceExpense)
    assert result.occurred_at is None


def test_judge_reconciliation_valid():
    mock_client = MagicMock()
    mock_message = MagicMock()
    mock_message.content = (
        '{"action": "merge", "matched_expense_id": 1, "confidence": 0.95, "reason": "matched"}'
    )
    mock_choice = MagicMock()
    mock_choice.message = mock_message
    mock_response = MagicMock()
    mock_response.choices = [mock_choice]
    mock_client.chat.completions.return_value = mock_response
    pdf_row = ParsedPdfRow(
        amount=Decimal("200.00"),
        occurred_at=datetime(2024, 1, 15, 10, 0, tzinfo=timezone.utc),
        description="Test",
        utr_id=None,
        source="pdf",
        payment_mode="upi",
        transaction_type="expense",
        raw_text=None,
    )
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
        verdict = judge_reconciliation(pdf_row, [{"id": 1}])
    assert isinstance(verdict, ReconcileVerdict)
    assert verdict.action in {"merge", "insert", "ask_user"}
    assert 0.0 <= verdict.confidence <= 1.0
    assert isinstance(verdict.confidence, float)


def test_judge_reconciliation_malformed_json():
    mock_client = MagicMock()
    mock_message = MagicMock()
    mock_message.content = "not valid json {"
    mock_choice = MagicMock()
    mock_choice.message = mock_message
    mock_response = MagicMock()
    mock_response.choices = [mock_choice]
    mock_client.chat.completions.return_value = mock_response
    pdf_row = ParsedPdfRow(
        amount=Decimal("200.00"),
        occurred_at=datetime(2024, 1, 15, 10, 0, tzinfo=timezone.utc),
        description="Test",
        utr_id=None,
        source="pdf",
        payment_mode="upi",
        transaction_type="expense",
        raw_text=None,
    )
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
        verdict = judge_reconciliation(pdf_row, [{"id": 1}])
    assert verdict.action == "ask_user"
    assert verdict.confidence == 0.0


def test_transcribe_audio_calls_saaras():
    mock_client = MagicMock()
    mock_transcript = MagicMock(transcript="transcript here", language_code="en-IN")
    mock_client.speech_to_text.transcribe.return_value = mock_transcript
    with patch("app.services.sarvam.saaras.get_sarvam_client", return_value=mock_client):
        transcript, lang = transcribe_audio(b"audio data")
    mock_client.speech_to_text.transcribe.assert_called_once()
    call_args = mock_client.speech_to_text.transcribe.call_args
    assert call_args[1].get("model") in ("saaras:v3", "saaras:v4")
    assert call_args[1].get("mode") in ("transcribe", "translate", "verbatim", "translit", "codemix")
    assert transcript == "transcript here"
    assert lang == "en-IN"


def test_parse_pdf_to_rows():
    payload = {
        "data": [
            {
                "amount": "50.00",
                "occurred_at": "2024-06-01T12:00:00+05:30",
                "description": "Coffee",
                "utr_id": None,
                "source": "pdf_phonepe",
                "payment_mode": "upi",
                "transaction_type": "expense",
                "raw_text": None,
            }
        ]
    }
    rows = parse_pdf_to_rows(payload)
    assert len(rows) == 1
    assert isinstance(rows[0].amount, Decimal)
    assert rows[0].occurred_at.tzinfo is not None
    assert rows[0].occurred_at.utcoffset() is not None


def test_parse_voice_expense_naive_date_to_utc():
    mock_client = MagicMock()
    mock_message = MagicMock()
    mock_message.content = (
        '{"amount": "100.00", "occurred_at": "2025-06-20", '
        '"description": "Test", "category": "Test", "payment_mode": "upi", '
        '"is_split": false, "transcript": "test", "detected_language": "en"}'
    )
    mock_choice = MagicMock()
    mock_choice.message = mock_message
    mock_response = MagicMock()
    mock_response.choices = [mock_choice]
    mock_client.chat.completions.return_value = mock_response
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
        result = parse_voice_expense("test")
    assert isinstance(result, ParsedVoiceExpense)
    assert result.occurred_at.tzinfo is not None
    assert result.occurred_at.utcoffset() is not None
    assert result.occurred_at.year == 2025
    assert result.occurred_at.month == 6
    assert result.occurred_at.day == 20


def test_judge_reconciliation_missing_keys():
    mock_client = MagicMock()
    mock_message = MagicMock()
    mock_message.content = '{"foo": "bar"}'
    mock_choice = MagicMock()
    mock_choice.message = mock_message
    mock_response = MagicMock()
    mock_response.choices = [mock_choice]
    mock_client.chat.completions.return_value = mock_response
    pdf_row = ParsedPdfRow(
        amount=Decimal("200.00"),
        occurred_at=datetime(2024, 1, 15, 10, 0, tzinfo=timezone.utc),
        description="Test",
        utr_id=None,
        source="pdf",
        payment_mode="upi",
        transaction_type="expense",
        raw_text=None,
    )
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
        verdict = judge_reconciliation(pdf_row, [{"id": 1}])
    assert verdict.action == "ask_user"
    assert verdict.confidence == 0.0

def test_parse_pdf_to_rows_html_table():
    raw_result = {
        "documents": [
            {
                "pages": [
                    {
                        "blocks": [
                            {
                                "text": (
                                    '<table border="1">'
                                    '<thead><tr><th>Date</th><th>Transaction Details</th><th>Type</th><th>Amount</th></tr></thead> '
                                    '<tbody><tr><td>25 Nov, 2026</td><td>Paid to Rahul via UPI UTR No:123456789012</td><td>DEBIT</td><td>₹500.00</td></tr>'
                                    '</tbody></table>'
                                )
                            }
                        ]
                    }
                ]
            }
        ]
    }
    result_rows = parse_pdf_to_rows(raw_result)
    assert len(result_rows) == 1
    row = result_rows[0]
    assert isinstance(row.amount, Decimal)
    assert row.amount == Decimal("500.00")
    assert row.occurred_at.tzinfo is not None
    assert row.occurred_at.utcoffset() is not None
    assert row.description == "Paid to Rahul via UPI"
    assert row.utr_id == "123456789012"
    assert row.transaction_type == "expense"
    assert row.payment_mode == "upi"
    assert row.raw_text is not None
