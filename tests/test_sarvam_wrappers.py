from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import httpx
import pytest

from app.api.deps import get_ai_judge, get_pdf_parser, get_voice_parser
from app.db.models import Expense, ExpenseStatus, PaymentMode, TransactionType
from app.schemas.ingestion import ParsedPdfRow, ParsedVoiceExpense
from app.schemas.reconcile import ReconcileVerdict
from app.services.sarvam import (
    DocumentAIError,
    LLMParseError,
    SarvamAPIError,
    extract_statement_total_debits,
    identify_language,
    judge_reconciliation,
    parse_document,
    parse_pdf_document,
    parse_pdf_to_rows,
    parse_voice_expense,
    transcribe_audio,
    translate_audio,
    translate_text,
    transliterate_text,
)
from app.services.sarvam.document_ai import _clean_amount, _parse_phonepe_date


def _mock_chat_response(content: str | None) -> MagicMock:
    mock_client = MagicMock()
    mock_message = MagicMock()
    mock_message.content = content
    mock_choice = MagicMock()
    mock_choice.message = mock_message
    mock_response = MagicMock()
    mock_response.choices = [mock_choice]
    mock_client.chat.completions.return_value = mock_response
    return mock_client


def test_parse_voice_expense_returns_decimal_and_utc():
    mock_client = _mock_chat_response(
        '{"amount": "150.00", "occurred_at": "2024-01-15T10:30:00+05:30", '
        '"description": "Lunch", "category": "Food", "payment_mode": "upi", '
        '"is_split": false, "transcript": "paid for lunch", "detected_language": "en"}'
    )
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
        result = parse_voice_expense("paid for lunch")
    assert isinstance(result, ParsedVoiceExpense)
    assert isinstance(result.amount, Decimal)
    assert not isinstance(result.amount, float)
    assert result.occurred_at == datetime(2024, 1, 15, 5, 0, 0, tzinfo=timezone.utc)
    assert result.description == "Lunch"


def test_parse_voice_expense_normalizes_none_description_and_upi():
    mock_client = _mock_chat_response(
        '{"amount": "75.00", "occurred_at": "2024-06-01T12:00:00+05:30", '
        '"description": null, "category": "Transport", "payment_mode": "UPI", '
        '"is_split": false, "transcript": "auto fare", "detected_language": "en"}'
    )
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
        result = parse_voice_expense("auto fare")
    assert isinstance(result, ParsedVoiceExpense)
    assert result.description == "auto fare"
    assert result.payment_mode == PaymentMode.UPI
    assert result.category == "Transport"


def test_parse_voice_expense_maps_card_and_unrecognized_mode_to_unknown():
    for mode in ("card", "CREDIT_CARD", "wallet"):
        mock_client = _mock_chat_response(
            f'{{"amount": "320.00", "occurred_at": null, '
            f'"description": "Groceries", "category": "Food", "payment_mode": "{mode}", '
            f'"is_split": false}}'
        )
        with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
            result = parse_voice_expense("groceries by card")
        assert result.payment_mode == PaymentMode.UNKNOWN


def test_parse_voice_expense_handles_empty_occurred_at():
    mock_client = _mock_chat_response(
        '{"amount": "100.00", "occurred_at": "", '
        '"description": "Test", "category": "Test", "payment_mode": "upi", '
        '"is_split": false, "transcript": "test", "detected_language": "en"}'
    )
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
        result = parse_voice_expense("test")
    assert isinstance(result, ParsedVoiceExpense)
    assert result.occurred_at is None


def test_parse_voice_expense_naive_ist_datetime_to_utc():
    mock_client = _mock_chat_response(
        '{"amount": "100.00", "occurred_at": "2025-06-20T14:30:00", '
        '"description": "Afternoon coffee", "category": "Food", "payment_mode": "upi", '
        '"is_split": false}'
    )
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
        result = parse_voice_expense("afternoon coffee")
    assert result.occurred_at == datetime(2025, 6, 20, 9, 0, 0, tzinfo=timezone.utc)

    # Naive date-only string is midnight IST -> 18:30 UTC previous day
    mock_client_date = _mock_chat_response(
        '{"amount": "100.00", "occurred_at": "2025-06-20", '
        '"description": "Test", "category": "Test", "payment_mode": "upi", '
        '"is_split": false}'
    )
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client_date):
        result_date = parse_voice_expense("test")
    assert result_date.occurred_at == datetime(2025, 6, 19, 18, 30, 0, tzinfo=timezone.utc)


def test_parse_voice_expense_handles_invalid_json_and_none_content():
    mock_invalid = _mock_chat_response("not valid json {")
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_invalid):
        with pytest.raises(LLMParseError):
            parse_voice_expense("spent 50 on tea")

    mock_none = _mock_chat_response(None)
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_none):
        with pytest.raises(LLMParseError):
            parse_voice_expense("spent 50 on tea")


def test_get_voice_parser_passes_filename_tuple_and_supports_multi_item():
    mock_stt_client = MagicMock()
    mock_stt_client.speech_to_text.transcribe.return_value = MagicMock(
        transcript="250 for lunch by upi and 40 for chai in cash",
        language_code="en-IN",
    )
    mock_llm_client = _mock_chat_response(
        '{"items": ['
        '{"amount": "250.00", "occurred_at": null, "description": "lunch", "category": "Food", "payment_mode": "upi"},'
        '{"amount": "40.00", "occurred_at": null, "description": "chai", "category": "Snacks", "payment_mode": "cash"}'
        "]}"
    )

    with (
        patch("app.services.sarvam.saaras.get_sarvam_client", return_value=mock_stt_client),
        patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_llm_client),
    ):
        parser = get_voice_parser()
        items = parser(b"fake-wav-bytes", "note.wav")

    mock_stt_client.speech_to_text.transcribe.assert_called_once()
    assert mock_stt_client.speech_to_text.transcribe.call_args.kwargs["file"] == (
        "note.wav",
        b"fake-wav-bytes",
    )
    assert len(items) == 2
    assert items[0].amount == Decimal("250.00")
    assert items[0].payment_mode == PaymentMode.UPI
    assert items[1].amount == Decimal("40.00")
    assert items[1].payment_mode == PaymentMode.CASH


def test_judge_reconciliation_valid():
    target_uuid = "550e8400-e29b-41d4-a716-446655440000"
    mock_client = _mock_chat_response(
        f'{{"action": "merge", "matched_expense_id": "{target_uuid}", "confidence": 0.95, "reason": "matched"}}'
    )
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
        verdict = judge_reconciliation(pdf_row, [{"id": target_uuid}])
    assert isinstance(verdict, ReconcileVerdict)
    assert verdict.action == "merge"
    assert verdict.matched_expense_id == UUID(target_uuid)
    assert 0.0 <= verdict.confidence <= 1.0
    assert isinstance(verdict.confidence, float)


def test_get_ai_judge_forwards_full_candidate_fields():
    cand_id = uuid4()
    cand_time = datetime(2026, 12, 20, 8, 15, tzinfo=timezone.utc)
    candidate = Expense(
        id=cand_id,
        amount=Decimal("40.00"),
        occurred_at=cand_time,
        description="morning filter coffee",
        category="Snacks",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
    )
    pdf_row = ParsedPdfRow(
        amount=Decimal("40.00"),
        occurred_at=datetime(2026, 12, 20, 8, 20, tzinfo=timezone.utc),
        description="DARSHINI COFFEE",
        utr_id="UTR123",
    )

    expected_verdict = ReconcileVerdict(
        action="merge",
        matched_expense_id=cand_id,
        confidence=0.95,
        reason="Coffee shop matches draft.",
    )
    with patch("app.api.deps.judge_reconciliation", return_value=expected_verdict) as mock_judge:
        judge = get_ai_judge()
        verdict = judge(pdf_row, [candidate])

    assert verdict == expected_verdict
    mock_judge.assert_called_once()
    passed_row, passed_candidates = mock_judge.call_args.args
    assert passed_row == pdf_row
    assert passed_candidates == [
        {
            "id": str(cand_id),
            "amount": Decimal("40.00"),
            "description": "morning filter coffee",
            "occurred_at": cand_time.isoformat(),
            "category": "Snacks",
            "payment_mode": "upi",
            "status": "draft",
        }
    ]


def test_judge_reconciliation_malformed_json():
    mock_client = _mock_chat_response("not valid json {")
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
        verdict = judge_reconciliation(
            pdf_row, [{"id": "550e8400-e29b-41d4-a716-446655440000"}]
        )
    assert verdict.action == "ask_user"
    assert verdict.confidence == 0.0


def test_judge_reconciliation_missing_keys():
    mock_client = _mock_chat_response('{"foo": "bar"}')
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
        verdict = judge_reconciliation(
            pdf_row, [{"id": "550e8400-e29b-41d4-a716-446655440000"}]
        )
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


def test_parse_pdf_to_rows_html_table():
    raw_result = {
        "documents": [
            {
                "pages": [
                    {
                        "blocks": [
                            {
                                "text": (
                                    '<table border="1"><thead ><tr ><th >Date</th ><th >Transaction Details</th ><th >Type</th ><th >Amount</th ></tr ></thead ><tbody ><tr ><td >Dec 24, 2026<br/>04:56 pm</td ><td >Paid to Parnika<br/>Transaction ID NB26122417444210351035612<br/>UTR No. 516164163089<br/>Airtel Prepaid Reference ID 1382381516<br/>Paid by XXXXXXXXXX124980</td ><td >DEBIT</td ><td >₹498</td ></tr ></tbody ></table >'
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
    assert row.amount == Decimal("498")
    assert row.occurred_at == datetime(2026, 12, 24, 11, 26, 0, tzinfo=timezone.utc)
    assert row.transaction_type == "expense"
    assert row.utr_id == "516164163089"
    assert row.payment_mode == "upi"
    assert row.raw_text is not None


def test_document_ai_polling_flow_and_pdf_parser():
    mock_client = MagicMock()
    start_resp = MagicMock()
    start_resp.model_dump.return_value = {"job_id": "job_123", "status": "pending", "run_id": "run_1"}
    mock_client.doc_ai.parse.return_value = start_resp

    status_pending = MagicMock()
    status_pending.model_dump.return_value = {"job_id": "job_123", "status": "running"}
    status_done = MagicMock()
    status_done.model_dump.return_value = {"job_id": "job_123", "status": "completed"}
    mock_client.doc_ai.get_status.side_effect = [status_pending, status_done]

    results_resp = MagicMock()
    results_resp.model_dump.return_value = {
        "documents": [
            {
                "pages": [
                    {
                        "blocks": [
                            {"text": "<p>Total Debits: ₹498.00</p>"},
                            {
                                "text": (
                                    "<table><tr><th>Date</th><th>Transaction Details</th><th>Type</th><th>Amount</th></tr>"
                                    "<tr><td>Dec 24, 2026<br/>04:56 pm</td>"
                                    "<td>Paid to Parnika<br/>UTR No. 516164163089</td>"
                                    "<td>DEBIT</td><td>₹498</td></tr></table>"
                                )
                            },
                        ]
                    }
                ]
            }
        ]
    }
    mock_client.doc_ai.get_results.return_value = results_resp

    with (
        patch("app.services.sarvam.document_ai.get_sarvam_client", return_value=mock_client),
        patch("app.services.sarvam.document_ai.time.sleep") as mock_sleep,
    ):
        parser = get_pdf_parser()
        batch = parser(b"%PDF-1.4 sample", "statement.pdf")

    mock_client.doc_ai.parse.assert_called_once_with(
        file=[("statement.pdf", b"%PDF-1.4 sample", "application/pdf")]
    )
    assert mock_client.doc_ai.get_status.call_count == 2
    mock_sleep.assert_called_once()
    mock_client.doc_ai.get_results.assert_called_once()
    assert len(batch.rows) == 1
    assert batch.rows[0].amount == Decimal("498")
    assert batch.rows[0].utr_id == "516164163089"
    assert batch.statement_total_debits == Decimal("498.00")


def test_document_ai_upload_ids_and_failure_status():
    mock_client = MagicMock()
    start_resp = MagicMock()
    start_resp.model_dump.return_value = {"job_id": "job_fail", "status": "pending", "run_id": "run_1"}
    mock_client.doc_ai.parse.return_value = start_resp

    status_failed = MagicMock()
    status_failed.model_dump.return_value = {"job_id": "job_fail", "status": "failed"}
    mock_client.doc_ai.get_status.return_value = status_failed

    with patch("app.services.sarvam.document_ai.get_sarvam_client", return_value=mock_client):
        resp = parse_document(upload_ids="upl_abc123")
        assert resp["job_id"] == "job_fail"
        mock_client.doc_ai.parse.assert_called_once_with(upload_ids="upl_abc123")

        with pytest.raises(DocumentAIError, match="failed"):
            parse_pdf_document(b"%PDF-1.4", "bad.pdf", poll_interval=0.0)


def test_extract_statement_total_debits_variants():
    assert extract_statement_total_debits({"statement_total_debits": "1250.50"}) == Decimal("1250.50")
    assert (
        extract_statement_total_debits(
            {"documents": [{"pages": [{"blocks": [{"text": "Total Paid: Rs. 2,340.00"}]}]}]}
        )
        == Decimal("2340.00")
    )
    assert extract_statement_total_debits({"documents": []}) is None


def test_prism_reads_sdk_response_attributes():
    mock_client = MagicMock()
    mock_client.text.identify_language.return_value = MagicMock(
        spec=["language_code"], language_code="hi-IN"
    )
    mock_client.text.translate.return_value = MagicMock(
        spec=["translated_text"], translated_text="I paid 200 rupees"
    )
    mock_client.text.transliterate.return_value = MagicMock(
        spec=["transliterated_text"], transliterated_text="maine 200 rupaye diye"
    )

    with patch("app.services.sarvam.prism.get_sarvam_client", return_value=mock_client):
        assert identify_language("मैंने 200 रुपये दिए") == "hi-IN"
        assert translate_text("मैंने 200 रुपये दिए") == "I paid 200 rupees"
        assert transliterate_text("मैंने 200 रुपये दिए") == "maine 200 rupaye diye"


def test_parse_voice_expense_handles_explicit_null_transcript_language_and_transaction_type():
    for raw_tt, expected_tt in [
        ("DEBIT", TransactionType.EXPENSE),
        ("EXPENSE", TransactionType.EXPENSE),
        ("CREDIT", TransactionType.INCOME),
    ]:
        mock_client = _mock_chat_response(
            f'{{"amount": "150.00", "occurred_at": null, "description": "Tea", '
            f'"payment_mode": "upi", "transaction_type": "{raw_tt}", '
            f'"transcript": null, "detected_language": null}}'
        )
        with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
            result = parse_voice_expense("chai 150", detected_language="hi-IN")
        assert result.transcript == "chai 150"
        assert result.detected_language == "hi-IN"
        assert result.transaction_type == expected_tt


def test_parse_voice_expense_rejects_non_dict_items_list():
    mock_client = _mock_chat_response('{"items": ["not a dict", 123, null]}')
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
        with pytest.raises(LLMParseError, match="no valid expense items"):
            parse_voice_expense("spent 50 on tea")


def test_document_ai_converts_httpx_transport_error():
    mock_client = MagicMock()
    start_resp = MagicMock()
    start_resp.model_dump.return_value = {"job_id": "job_net", "status": "pending"}
    mock_client.doc_ai.parse.return_value = start_resp
    mock_client.doc_ai.get_status.side_effect = httpx.ConnectError("connection reset")

    with patch("app.services.sarvam.document_ai.get_sarvam_client", return_value=mock_client):
        with pytest.raises(DocumentAIError, match="get_status failed"):
            parse_pdf_document(b"%PDF-1.4", "stmt.pdf", poll_interval=0.0)


def test_clean_amount_handles_currency_prefixes_suffixes_and_commas():
    assert _clean_amount("Rs. 498") == Decimal("498.00")
    assert _clean_amount("₹498.00 Dr.") == Decimal("498.00")
    assert _clean_amount("INR 1,250.50") == Decimal("1250.50")
    assert _clean_amount("Rs. 498.") == Decimal("498.00")
    assert _clean_amount(".50") == Decimal("0.50")
    assert _clean_amount("₹1,25,000.50") == Decimal("125000.50")
    assert _clean_amount("₹12 500.00") == Decimal("12500.00")
    assert _clean_amount("₹1 25 000.50 Cr.") == Decimal("125000.50")
    assert _clean_amount("Rs. 0.00") is None
    assert _clean_amount("no number here") is None
    assert _clean_amount("") is None
    # Reject malformed multi-number or trailing-garbage strings
    assert _clean_amount("₹100.00 ₹200.00") is None
    assert _clean_amount("Rs. 498 + 20") is None
    assert _clean_amount("100.00 200.00") is None
    assert _clean_amount("₹12 34") is None
    assert _clean_amount("Order 123: ₹498.00") is None


def test_document_ai_handles_explicit_none_nested_fields():
    payloads = [
        {"documents": None},
        {"documents": [{"pages": None}]},
        {"documents": [{"pages": [{"blocks": None}]}]},
        {"documents": [{"pages": [{"blocks": [{"text": None}]}]}]},
    ]
    for payload in payloads:
        assert parse_pdf_to_rows(payload) == []
        assert extract_statement_total_debits(payload) is None


def test_sarvam_wrappers_convert_httpx_connect_error_to_sarvam_api_error():
    err = httpx.ConnectError("network unreachable")

    # saaras.py
    mock_stt = MagicMock()
    mock_stt.speech_to_text.transcribe.side_effect = err
    mock_stt.speech_to_text.translate.side_effect = err
    with patch("app.services.sarvam.saaras.get_sarvam_client", return_value=mock_stt):
        with pytest.raises(SarvamAPIError):
            transcribe_audio(b"audio")
        with pytest.raises(SarvamAPIError):
            translate_audio(b"audio")

    # prism.py
    mock_prism = MagicMock()
    mock_prism.text.identify_language.side_effect = err
    mock_prism.text.translate.side_effect = err
    mock_prism.text.transliterate.side_effect = err
    with patch("app.services.sarvam.prism.get_sarvam_client", return_value=mock_prism):
        with pytest.raises(SarvamAPIError):
            identify_language("hello")
        with pytest.raises(SarvamAPIError):
            translate_text("hello")
        with pytest.raises(SarvamAPIError):
            transliterate_text("hello")

    # llm_105b.py
    mock_llm = MagicMock()
    mock_llm.chat.completions.side_effect = err
    pdf_row = ParsedPdfRow(
        amount=Decimal("100.00"),
        occurred_at=datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc),
        description="TEST",
    )
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_llm):
        with pytest.raises(SarvamAPIError):
            parse_voice_expense("spent 100")
        verdict = judge_reconciliation(pdf_row, [{"id": str(uuid4())}])
        assert verdict.action == "ask_user"
        assert verdict.confidence == 0.0


def test_llm_105b_handles_empty_choices():
    mock_llm = MagicMock()
    mock_resp = MagicMock()
    mock_resp.choices = []
    mock_llm.chat.completions.return_value = mock_resp

    pdf_row = ParsedPdfRow(
        amount=Decimal("100.00"),
        occurred_at=datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc),
        description="TEST",
    )
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_llm):
        with pytest.raises(LLMParseError, match="no choices"):
            parse_voice_expense("spent 100")
        verdict = judge_reconciliation(pdf_row, [{"id": str(uuid4())}])
        assert verdict.action == "ask_user"
        assert verdict.confidence == 0.0


def test_parse_voice_expense_coerces_null_is_split_and_disables_reasoning():
    mock_client = _mock_chat_response(
        '{"items": [{"amount": "90.00", "occurred_at": null, "description": "Juice", '
        '"payment_mode": "upi", "is_split": null}]}'
    )
    with patch("app.services.sarvam.llm_105b.get_sarvam_client", return_value=mock_client):
        result = parse_voice_expense("juice 90")
    assert result.is_split is False
    assert mock_client.chat.completions.call_args.kwargs["reasoning_effort"] is None


def test_parse_phonepe_date_supports_seconds():
    assert _parse_phonepe_date("Dec 24, 2026 04:56:12 pm") == datetime(
        2026, 12, 24, 11, 26, 12, tzinfo=timezone.utc
    )
    assert _parse_phonepe_date("24 Dec, 2026 04:56:12 PM") == datetime(
        2026, 12, 24, 11, 26, 12, tzinfo=timezone.utc
    )


def test_parse_pdf_to_rows_skips_malformed_ocr_rows_without_raising():
    long_utr = "U" * 120  # exceeds ParsedPdfRow utr_id max_length=100
    raw_result = {
        "data": [
            {"amount": "-50.00", "occurred_at": "bad-date", "description": ""},
            "not-a-dict",
        ],
        "documents": [
            {
                "pages": [
                    {
                        "blocks": [
                            {
                                "text": (
                                    "<table>"
                                    "<tr><th>Date</th><th>Transaction Details</th><th>Type</th><th>Amount</th></tr>"
                                    f"<tr><td>Dec 24, 2026<br/>04:56 pm</td>"
                                    f"<td>Paid to BadRow<br/>UTR No. {long_utr}</td>"
                                    f"<td>DEBIT</td><td>₹199</td></tr>"
                                    "<tr><td>Dec 24, 2026<br/>05:00 pm</td>"
                                    "<td>Paid to ValidShop<br/>UTR No. 516164163099</td>"
                                    "<td>DEBIT</td><td>₹299</td></tr>"
                                    "</table>"
                                )
                            }
                        ]
                    }
                ]
            }
        ],
    }
    rows = parse_pdf_to_rows(raw_result)
    assert len(rows) == 1
    assert rows[0].description == "Paid to ValidShop"
    assert rows[0].amount == Decimal("299.00")
    assert rows[0].utr_id == "516164163099"

    from app.services.pdf_ingestion import compute_debit_checksum
    from app.services.sarvam import parse_pdf_to_rows_with_stats

    rows_with_stats, skipped_malformed = parse_pdf_to_rows_with_stats(raw_result)
    assert len(rows_with_stats) == 1
    assert skipped_malformed == 3
    parsed_total, checksum_passed, discrepancy = compute_debit_checksum(
        rows_with_stats,
        statement_total_debits=None,
        skipped_malformed_rows=skipped_malformed,
    )
    assert parsed_total == Decimal("299.00")
    assert checksum_passed is False
    assert discrepancy == Decimal("0.00")


def test_get_sarvam_client_fails_fast_on_blank_key_and_caches():
    from app.services.sarvam import client as sarvam_client

    sarvam_client._build_sarvam_client.cache_clear()
    blank_settings = MagicMock(sarvam_api_key="   ")
    with patch.object(sarvam_client, "get_settings", return_value=blank_settings):
        with pytest.raises(sarvam_client.SarvamServiceError, match="SARVAM_API_KEY"):
            sarvam_client.get_sarvam_client()

    valid_settings = MagicMock(sarvam_api_key="sk-test-key")
    with (
        patch.object(sarvam_client, "get_settings", return_value=valid_settings),
        patch.object(sarvam_client, "SarvamAI", side_effect=lambda api_subscription_key: MagicMock(key=api_subscription_key)) as mock_cls,
    ):
        c1 = sarvam_client.get_sarvam_client()
        c2 = sarvam_client.get_sarvam_client()
        assert c1 is c2
        mock_cls.assert_called_once_with(api_subscription_key="sk-test-key")
    sarvam_client._build_sarvam_client.cache_clear()
