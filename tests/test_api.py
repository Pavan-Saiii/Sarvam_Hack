from collections.abc import Generator
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import get_ai_judge, get_pdf_parser, get_voice_parser
from app.core.timezone import IST
from app.db.models import Expense, ExpenseStatus, PaymentMode, TransactionType
from app.db.session import get_db
from app.main import app
from app.schemas.ingestion import ParsedPdfRow, ParsedVoiceExpense
from app.schemas.reconcile import ReconcileVerdict
from app.services.pdf_ingestion import ParsedPdfBatch
from app.services.sarvam import DocumentAIError, LLMParseError, SarvamAPIError


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


@pytest.fixture
def client(db_session: Session) -> Generator[TestClient, None, None]:
    """FastAPI TestClient bound to the rolled-back PostgreSQL session."""

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def test_health_check(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "ok"}


def test_expenses_crud_filters_and_soft_delete(client: TestClient) -> None:
    # Create UPI expense in IST Dec 20 (2026-12-20 00:30 IST == 2026-12-19 19:00 UTC)
    upi_resp = client.post(
        "/expenses",
        json={
            "amount": "250.00",
            "occurred_at": datetime(2026, 12, 20, 0, 30, tzinfo=IST).isoformat(),
            "description": "late dinner",
            "category": "Food",
            "source": "manual",
            "payment_mode": "upi",
            "status": "draft",
            "transaction_type": "expense",
            "is_split": True,
        },
    )
    assert upi_resp.status_code == 201
    upi_id = upi_resp.json()["id"]

    cash_resp = client.post(
        "/expenses",
        json={
            "amount": "40.00",
            "occurred_at": datetime(2026, 12, 21, 9, 0, tzinfo=IST).isoformat(),
            "description": "chai cash",
            "category": "Snacks",
            "source": "manual",
            "payment_mode": "cash",
            "status": "draft",
            "transaction_type": "expense",
        },
    )
    assert cash_resp.status_code == 201
    cash_id = cash_resp.json()["id"]

    # Duplicate active utr_id conflict -> 409
    dup_payload = {
        "amount": "99.00",
        "occurred_at": _utc(2026, 12, 20, 10, 0).isoformat(),
        "description": "First",
        "utr_id": "UTR_API_DUP",
        "source": "manual",
        "payment_mode": "upi",
        "status": "verified",
        "transaction_type": "expense",
    }
    assert client.post("/expenses", json=dup_payload).status_code == 201
    assert client.post("/expenses", json=dup_payload).status_code == 409

    # Filter by IST date (2026-12-20 must include the 00:30 IST / Dec 19 19:00 UTC row)
    dec20 = client.get(
        "/expenses",
        params={"start_date": "2026-12-20", "end_date": "2026-12-20"},
    )
    assert dec20.status_code == 200
    dec20_ids = {item["id"] for item in dec20.json()}
    assert upi_id in dec20_ids
    assert cash_id not in dec20_ids

    # Filter by payment_mode
    cash_only = client.get("/expenses", params={"payment_mode": "cash"})
    assert cash_only.status_code == 200
    assert [item["id"] for item in cash_only.json()] == [cash_id]

    # Invalid date range -> 400
    bad_range = client.get(
        "/expenses",
        params={"start_date": "2026-12-22", "end_date": "2026-12-20"},
    )
    assert bad_range.status_code == 400

    # PATCH update user fields
    patch_resp = client.patch(
        f"/expenses/{upi_id}",
        json={"description": "team dinner", "category": "Dining", "is_split": True},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["description"] == "team dinner"
    assert patch_resp.json()["category"] == "Dining"

    # PATCH non-nullable source with null -> 400
    null_source_resp = client.patch(
        f"/expenses/{upi_id}",
        json={"source": None},
    )
    assert null_source_resp.status_code == 400

    # PATCH soft-delete
    del_resp = client.patch(f"/expenses/{cash_id}", json={"is_deleted": True})
    assert del_resp.status_code == 200
    assert del_resp.json()["is_deleted"] is True

    active_ids = {item["id"] for item in client.get("/expenses").json()}
    assert cash_id not in active_ids
    assert client.patch(f"/expenses/{cash_id}", json={"description": "nope"}).status_code == 404


def test_link_reimbursement_endpoint(client: TestClient) -> None:
    dinner = client.post(
        "/expenses",
        json={
            "amount": "1200.00",
            "occurred_at": _utc(2026, 12, 10, 14, 0).isoformat(),
            "description": "Group dinner",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "expense",
            "is_split": True,
        },
    ).json()
    solo = client.post(
        "/expenses",
        json={
            "amount": "200.00",
            "occurred_at": _utc(2026, 12, 10, 15, 0).isoformat(),
            "description": "Solo coffee",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "expense",
            "is_split": False,
        },
    ).json()
    payback = client.post(
        "/expenses",
        json={
            "amount": "600.00",
            "occurred_at": _utc(2026, 12, 11, 10, 0).isoformat(),
            "description": "Friend payback",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "income",
        },
    ).json()

    # Non-split parent -> 400
    bad = client.post(
        f"/expenses/{solo['id']}/link-reimbursement",
        json={"reimbursement_id": payback["id"]},
    )
    assert bad.status_code == 400

    # Valid link -> 200
    ok = client.post(
        f"/expenses/{dinner['id']}/link-reimbursement",
        json={"reimbursement_id": payback["id"]},
    )
    assert ok.status_code == 200
    assert ok.json()["transaction_type"] == "reimbursement"
    assert ok.json()["parent_transaction_id"] == dinner["id"]


def test_voice_endpoint_empty_upload_and_multi_item_parse(client: TestClient) -> None:
    def fake_voice_parser(audio_bytes: bytes, filename: str) -> list[ParsedVoiceExpense]:
        assert audio_bytes == b"fake-audio-bytes"
        assert filename == "note.wav"
        return [
            ParsedVoiceExpense(
                amount=Decimal("250.00"),
                occurred_at=_utc(2026, 12, 20, 7, 0),
                description="lunch",
                category="Food",
                payment_mode=PaymentMode.UPI,
                transcript="lunch note",
            ),
            ParsedVoiceExpense(
                amount=Decimal("40.00"),
                occurred_at=_utc(2026, 12, 20, 11, 0),
                description="chai",
                category="Snacks",
                payment_mode=PaymentMode.CASH,
                transcript="chai note",
            ),
        ]

    app.dependency_overrides[get_voice_parser] = lambda: fake_voice_parser

    # Empty upload -> 400
    empty_resp = client.post(
        "/expenses/voice",
        files={"file": ("empty.wav", b"", "audio/wav")},
    )
    assert empty_resp.status_code == 400

    resp = client.post(
        "/expenses/voice",
        files={"file": ("note.wav", b"fake-audio-bytes", "audio/wav")},
    )
    assert resp.status_code == 201
    items = resp.json()
    assert len(items) == 2
    assert {item["status"] for item in items} == {"draft"}
    assert {item["source"] for item in items} == {"voice"}
    assert {item["payment_mode"] for item in items} == {"upi", "cash"}


def test_pdf_import_reconciliation_noise_checksum_and_reupload(
    client: TestClient, db_session: Session
) -> None:
    upi_draft = Expense(
        amount=Decimal("250.00"),
        occurred_at=_utc(2026, 12, 20, 7, 0),
        description="lunch with team",
        category="Food",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
        is_split=True,
    )
    cash_draft = Expense(
        amount=Decimal("40.00"),
        occurred_at=_utc(2026, 12, 20, 11, 0),
        description="chai cash",
        category="Snacks",
        source="voice",
        payment_mode=PaymentMode.CASH.value,
        status=ExpenseStatus.DRAFT.value,
    )
    db_session.add_all([upi_draft, cash_draft])
    db_session.flush()

    batch = ParsedPdfBatch(
        rows=[
            ParsedPdfRow(
                amount=Decimal("250.00"),
                occurred_at=_utc(2026, 12, 20, 7, 15),
                description="SWIGGY",
                utr_id="UTR_PDF_250",
            ),
            ParsedPdfRow(
                amount=Decimal("180.00"),
                occurred_at=_utc(2026, 12, 20, 9, 0),
                description="RAPIDO AUTO",
                utr_id="UTR_PDF_180",
            ),
            ParsedPdfRow(
                amount=Decimal("40.00"),
                occurred_at=_utc(2026, 12, 20, 11, 5),
                description="CHAI POINT UPI",
                utr_id="UTR_PDF_40",
            ),
            ParsedPdfRow(
                amount=Decimal("1.00"),
                occurred_at=_utc(2026, 12, 20, 12, 0),
                description="AUTOPAY MANDATE VERIFY",
                utr_id="UTR_PDF_NOISE_1",
            ),
        ],
        statement_total_debits=Decimal("471.00"),
    )
    app.dependency_overrides[get_pdf_parser] = lambda: (
        lambda data, filename: batch
    )

    first = client.post(
        "/imports/pdf",
        files={"file": ("stmt.pdf", b"%PDF-fake", "application/pdf")},
    )
    assert first.status_code == 200
    s1 = first.json()
    assert s1["total_rows"] == 4
    assert s1["merged"] == 1
    assert s1["inserted"] == 2
    assert s1["skipped"] == 0
    assert s1["ignored"] == 1
    assert s1["needs_review"] == 0
    assert Decimal(s1["parsed_debit_total"]) == Decimal("471.00")
    assert s1["checksum_passed"] is True
    assert Decimal(s1["discrepancy"]) == Decimal("0.00")

    # Merged draft preserved user fields; cash draft remained untouched
    db_session.refresh(upi_draft)
    db_session.refresh(cash_draft)
    assert upi_draft.status == ExpenseStatus.VERIFIED.value
    assert upi_draft.utr_id == "UTR_PDF_250"
    assert upi_draft.description == "lunch with team"
    assert upi_draft.category == "Food"
    assert upi_draft.is_split is True
    assert cash_draft.status == ExpenseStatus.DRAFT.value
    assert cash_draft.utr_id is None

    # Exact duplicate re-upload -> 0 new rows created
    second = client.post(
        "/imports/pdf",
        files={"file": ("stmt.pdf", b"%PDF-fake", "application/pdf")},
    )
    assert second.status_code == 200
    s2 = second.json()
    assert s2["merged"] == 0
    assert s2["inserted"] == 0
    assert s2["skipped"] == 3
    assert s2["ignored"] == 1
    assert s2["needs_review"] == 0

    # Checksum mismatch detection
    mismatch_batch = ParsedPdfBatch(
        rows=[
            ParsedPdfRow(
                amount=Decimal("100.00"),
                occurred_at=_utc(2026, 12, 22, 10, 0),
                description="BOOK STORE",
                utr_id="UTR_MISMATCH_100",
            )
        ],
        statement_total_debits=Decimal("110.00"),
    )
    app.dependency_overrides[get_pdf_parser] = lambda: (
        lambda data, filename: mismatch_batch
    )
    mismatch = client.post(
        "/imports/pdf",
        files={"file": ("mismatch.pdf", b"%PDF-fake", "application/pdf")},
    )
    assert mismatch.status_code == 200
    sm = mismatch.json()
    assert sm["checksum_passed"] is False
    assert Decimal(sm["discrepancy"]) == Decimal("-10.00")

    # Malformed OCR rows propagate without inflating total_rows and fail checksum when statement total is missing
    malformed_batch = ParsedPdfBatch(
        rows=[
            ParsedPdfRow(
                amount=Decimal("55.00"),
                occurred_at=_utc(2026, 12, 23, 10, 0),
                description="GOOD ROW",
                utr_id="UTR_MALFORMED_CHECK_55",
            )
        ],
        statement_total_debits=None,
        skipped_malformed_rows=2,
    )
    app.dependency_overrides[get_pdf_parser] = lambda: (
        lambda data, filename: malformed_batch
    )
    malformed = client.post(
        "/imports/pdf",
        files={"file": ("malformed.pdf", b"%PDF-fake", "application/pdf")},
    )
    assert malformed.status_code == 200
    smal = malformed.json()
    assert smal["total_rows"] == 1
    assert smal["skipped_malformed_rows"] == 2
    assert smal["checksum_passed"] is False


def test_review_queue_and_resolve_merge(
    client: TestClient, db_session: Session
) -> None:
    d1 = Expense(
        amount=Decimal("40.00"),
        occurred_at=_utc(2026, 12, 20, 8, 0),
        description="morning tea",
        category="Snacks",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
    )
    d2 = Expense(
        amount=Decimal("40.00"),
        occurred_at=_utc(2026, 12, 20, 9, 0),
        description="coffee",
        category="Snacks",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
    )
    db_session.add_all([d1, d2])
    db_session.flush()

    official_ts = _utc(2026, 12, 20, 8, 12)
    batch = ParsedPdfBatch(
        rows=[
            ParsedPdfRow(
                amount=Decimal("40.00"),
                occurred_at=official_ts,
                description="PAYTM MERCHANT",
                utr_id="UTR_REVIEW_MERGE",
            )
        ]
    )
    app.dependency_overrides[get_pdf_parser] = lambda: (
        lambda data, filename: batch
    )
    app.dependency_overrides[get_ai_judge] = lambda: (
        lambda row, candidates: ReconcileVerdict(
            action="merge",
            matched_expense_id=str(d1.id),
            confidence=0.65,
            reason="Ambiguous merchant name.",
        )
    )

    imp = client.post(
        "/imports/pdf",
        files={"file": ("ambig.pdf", b"%PDF-fake", "application/pdf")},
    )
    assert imp.status_code == 200
    assert imp.json()["needs_review"] == 1
    review_id = imp.json()["needs_review_ids"][0]

    queue = client.get("/review")
    assert queue.status_code == 200
    items = queue.json()
    assert len(items) == 1
    assert items[0]["expense"]["id"] == review_id
    assert {c["id"] for c in items[0]["candidates"]} == {str(d1.id), str(d2.id)}

    resolve = client.post(
        f"/review/{review_id}/resolve",
        json={"action": "merge", "target_draft_id": str(d1.id)},
    )
    assert resolve.status_code == 200
    body = resolve.json()
    assert body["action"] == "merge"
    assert body["resolved_expense"]["id"] == str(d1.id)
    assert body["resolved_expense"]["status"] == "verified"
    assert body["resolved_expense"]["utr_id"] == "UTR_REVIEW_MERGE"
    assert body["resolved_expense"]["description"] == "morning tea"
    assert body["merged_or_deleted_id"] == review_id

    review_row = db_session.get(Expense, UUID(review_id))
    assert review_row is not None
    assert review_row.is_deleted is True

    db_session.refresh(d2)
    assert d2.status == ExpenseStatus.DRAFT.value
    assert client.get("/review").json() == []


def test_review_resolve_keep_both(
    client: TestClient, db_session: Session
) -> None:
    d1 = Expense(
        amount=Decimal("60.00"),
        occurred_at=_utc(2026, 12, 21, 8, 0),
        description="metro card",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
    )
    d2 = Expense(
        amount=Decimal("60.00"),
        occurred_at=_utc(2026, 12, 21, 9, 0),
        description="bus ticket",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
    )
    db_session.add_all([d1, d2])
    db_session.flush()

    batch = ParsedPdfBatch(
        rows=[
            ParsedPdfRow(
                amount=Decimal("60.00"),
                occurred_at=_utc(2026, 12, 21, 8, 30),
                description="TRANSIT UPI",
                utr_id="UTR_REVIEW_KEEP_BOTH",
            )
        ]
    )
    app.dependency_overrides[get_pdf_parser] = lambda: (
        lambda data, filename: batch
    )
    app.dependency_overrides[get_ai_judge] = lambda: None
    imp = client.post(
        "/imports/pdf",
        files={"file": ("keep.pdf", b"%PDF-fake", "application/pdf")},
    )
    assert imp.status_code == 200
    assert imp.json()["needs_review"] == 1
    review_id = imp.json()["needs_review_ids"][0]

    resolve = client.post(
        f"/review/{review_id}/resolve",
        json={"action": "keep_both", "target_draft_id": str(d1.id)},
    )
    assert resolve.status_code == 200
    body = resolve.json()
    assert body["action"] == "keep_both"
    assert set(body["verified_ids"]) == {review_id, str(d1.id)}

    review_row = db_session.get(Expense, UUID(review_id))
    assert review_row is not None
    assert review_row.is_deleted is False
    assert review_row.status == ExpenseStatus.VERIFIED.value

    db_session.refresh(d1)
    assert d1.status == ExpenseStatus.VERIFIED.value
    assert client.get("/review").json() == []


def test_analytics_summary_endpoint(
    client: TestClient, db_session: Session
) -> None:
    latest_pdf_ts = datetime(2026, 11, 28, 18, 30, tzinfo=IST).astimezone(
        timezone.utc
    )
    dinner = Expense(
        amount=Decimal("1200.00"),
        occurred_at=latest_pdf_ts,
        description="Team dinner",
        category="Food",
        utr_id="UTR_ANALYTICS_1",
        source="pdf_phonepe",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.VERIFIED.value,
        transaction_type=TransactionType.EXPENSE.value,
        is_split=True,
    )
    payback_next_month = Expense(
        amount=Decimal("400.00"),
        occurred_at=datetime(2026, 12, 2, 10, 0, tzinfo=IST).astimezone(
            timezone.utc
        ),
        description="Payback",
        source="pdf_phonepe",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.VERIFIED.value,
        transaction_type=TransactionType.REIMBURSEMENT.value,
    )
    cash_chai = Expense(
        amount=Decimal("40.00"),
        occurred_at=datetime(2026, 11, 15, 9, 0, tzinfo=IST).astimezone(
            timezone.utc
        ),
        description="Chai",
        category="Snacks",
        source="voice",
        payment_mode=PaymentMode.CASH.value,
        status=ExpenseStatus.DRAFT.value,
        transaction_type=TransactionType.EXPENSE.value,
    )
    uncategorized = Expense(
        amount=Decimal("100.00"),
        occurred_at=datetime(2026, 11, 16, 12, 0, tzinfo=IST).astimezone(
            timezone.utc
        ),
        description="Misc shop",
        category=None,
        source="manual",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
        transaction_type=TransactionType.EXPENSE.value,
    )
    unknown_card = Expense(
        amount=Decimal("75.00"),
        occurred_at=datetime(2026, 11, 17, 15, 0, tzinfo=IST).astimezone(
            timezone.utc
        ),
        description="Card fee",
        category=None,
        source="voice",
        payment_mode=PaymentMode.UNKNOWN.value,
        status=ExpenseStatus.DRAFT.value,
        transaction_type=TransactionType.EXPENSE.value,
    )
    excluded = [
        Expense(
            amount=Decimal("5000.00"),
            occurred_at=latest_pdf_ts,
            description="Self transfer",
            source="pdf_phonepe",
            payment_mode=PaymentMode.UPI.value,
            status=ExpenseStatus.VERIFIED.value,
            transaction_type=TransactionType.TRANSFER.value,
        ),
        Expense(
            amount=Decimal("1.00"),
            occurred_at=latest_pdf_ts,
            description="Noise",
            source="pdf_phonepe",
            payment_mode=PaymentMode.UPI.value,
            status=ExpenseStatus.VERIFIED.value,
            transaction_type=TransactionType.IGNORED.value,
        ),
    ]
    db_session.add_all([dinner, payback_next_month, cash_chai, uncategorized, unknown_card, *excluded])
    db_session.flush()
    payback_next_month.parent_transaction_id = dinner.id
    db_session.flush()

    resp = client.get("/analytics/summary", params={"year": 2026, "month": 11})
    assert resp.status_code == 200
    data = resp.json()
    assert data["year"] == 2026
    assert data["month"] == 11
    assert Decimal(data["gross_spend"]) == Decimal("1415.00")
    assert Decimal(data["total_reimbursed"]) == Decimal("400.00")
    assert Decimal(data["net_spend"]) == Decimal("1015.00")
    assert Decimal(data["upi_total"]) == Decimal("1300.00")
    assert Decimal(data["cash_total"]) == Decimal("40.00")
    assert Decimal(data["unknown_total"]) == Decimal("75.00")
    assert (
        Decimal(data["upi_total"])
        + Decimal(data["cash_total"])
        + Decimal(data["unknown_total"])
        == Decimal(data["gross_spend"])
    )
    assert data["category_breakdown"] == [
        {"category": "Food", "total": "1200.00"},
        {"category": "Uncategorized", "total": "175.00"},
        {"category": "Snacks", "total": "40.00"},
    ]
    parsed_vt = datetime.fromisoformat(data["verified_through"])
    assert parsed_vt == latest_pdf_ts


def test_voice_and_pdf_routes_map_sarvam_errors_to_http_status(client: TestClient) -> None:
    def fail_voice_parse(audio_bytes: bytes, filename: str) -> list[ParsedVoiceExpense]:
        raise LLMParseError("malformed JSON")

    app.dependency_overrides[get_voice_parser] = lambda: fail_voice_parse
    resp_422 = client.post(
        "/expenses/voice",
        files={"file": ("note.wav", b"fake-audio", "audio/wav")},
    )
    assert resp_422.status_code == 422

    def fail_voice_upstream(audio_bytes: bytes, filename: str) -> list[ParsedVoiceExpense]:
        raise SarvamAPIError("upstream 503")

    app.dependency_overrides[get_voice_parser] = lambda: fail_voice_upstream
    resp_502_voice = client.post(
        "/expenses/voice",
        files={"file": ("note.wav", b"fake-audio", "audio/wav")},
    )
    assert resp_502_voice.status_code == 502

    def fail_pdf(data: bytes, filename: str) -> ParsedPdfBatch:
        raise DocumentAIError("job failed")

    app.dependency_overrides[get_pdf_parser] = lambda: fail_pdf
    resp_502_pdf = client.post(
        "/imports/pdf",
        files={"file": ("stmt.pdf", b"%PDF-fake", "application/pdf")},
    )
    assert resp_502_pdf.status_code == 502


def test_expense_fk_integrity_error_and_max_length_validation(client: TestClient) -> None:
    missing_parent = str(uuid4())
    fk_resp = client.post(
        "/expenses",
        json={
            "amount": "120.00",
            "occurred_at": _utc(2026, 12, 20, 10, 0).isoformat(),
            "description": "Reimbursement with invalid parent",
            "source": "manual",
            "payment_mode": "upi",
            "status": "draft",
            "transaction_type": "reimbursement",
            "parent_transaction_id": missing_parent,
        },
    )
    assert fk_resp.status_code == 400
    assert "parent_transaction_id" in fk_resp.json()["detail"]

    # Valid expense for PATCH checks
    created = client.post(
        "/expenses",
        json={
            "amount": "80.00",
            "occurred_at": _utc(2026, 12, 20, 11, 0).isoformat(),
            "description": "Snacks",
            "source": "manual",
            "payment_mode": "upi",
            "status": "draft",
            "transaction_type": "expense",
        },
    )
    assert created.status_code == 201
    exp_id = created.json()["id"]

    patch_fk = client.patch(
        f"/expenses/{exp_id}",
        json={"parent_transaction_id": missing_parent},
    )
    assert patch_fk.status_code == 400
    assert "parent_transaction_id" in patch_fk.json()["detail"]

    # max_length checks -> 422
    long_cat = client.post(
        "/expenses",
        json={
            "amount": "50.00",
            "occurred_at": _utc(2026, 12, 20, 12, 0).isoformat(),
            "description": "Long category",
            "category": "x" * 101,
            "source": "manual",
            "payment_mode": "upi",
            "status": "draft",
            "transaction_type": "expense",
        },
    )
    assert long_cat.status_code == 422

    long_utr = client.patch(f"/expenses/{exp_id}", json={"utr_id": "u" * 101})
    assert long_utr.status_code == 422

    long_src = client.patch(f"/expenses/{exp_id}", json={"source": "s" * 51})
    assert long_src.status_code == 422

    # --- Additional edge-case coverage ---


def test_pdf_import_empty_upload_returns_400(client: TestClient) -> None:
    resp = client.post(
        "/imports/pdf",
        files={"file": ("empty.pdf", b"", "application/pdf")},
    )
    assert resp.status_code == 400


def test_expenses_and_reimbursement_missing_ids_return_404(client: TestClient) -> None:
    missing_id = str(uuid4())
    assert (
        client.patch(f"/expenses/{missing_id}", json={"description": "nope"}).status_code
        == 404
    )
    assert (
        client.post(
            f"/expenses/{missing_id}/link-reimbursement",
            json={"reimbursement_id": str(uuid4())},
        ).status_code
        == 404
    )


def test_analytics_summary_empty_month_and_invalid_month(client: TestClient) -> None:
    empty = client.get("/analytics/summary", params={"year": 2025, "month": 1})
    assert empty.status_code == 200
    data = empty.json()
    assert Decimal(data["gross_spend"]) == Decimal("0.00")
    assert Decimal(data["net_spend"]) == Decimal("0.00")
    assert data["category_breakdown"] == []
    assert data["verified_through"] is None

    bad_month = client.get("/analytics/summary", params={"year": 2026, "month": 13})
    assert bad_month.status_code == 422


def test_invalid_uuid_path_returns_422(client: TestClient) -> None:
    assert client.patch("/expenses/not-a-uuid", json={"description": "x"}).status_code == 422
    assert (
        client.post(
            "/review/not-a-uuid/resolve",
            json={"action": "merge", "target_draft_id": str(uuid4())},
        ).status_code
        == 422
    )



def test_review_resolve_guards_and_keep_both_isolation(
    client: TestClient, db_session: Session
) -> None:
    ts = _utc(2026, 12, 22, 10, 0)
    review_row = Expense(
        amount=Decimal("100.00"),
        occurred_at=ts,
        description="UPI SHOP",
        utr_id="UTR_GUARD_REVIEW",
        source="pdf_phonepe",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.NEEDS_REVIEW.value,
        transaction_type=TransactionType.EXPENSE.value,
    )
    cash_draft = Expense(
        amount=Decimal("100.00"),
        occurred_at=ts,
        description="cash snack",
        source="voice",
        payment_mode=PaymentMode.CASH.value,
        status=ExpenseStatus.DRAFT.value,
        transaction_type=TransactionType.EXPENSE.value,
    )
    wrong_amount_draft = Expense(
        amount=Decimal("200.00"),
        occurred_at=ts,
        description="different amount",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
        transaction_type=TransactionType.EXPENSE.value,
    )
    wrong_type_draft = Expense(
        amount=Decimal("100.00"),
        occurred_at=ts,
        description="friend payback",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
        transaction_type=TransactionType.INCOME.value,
    )
    unrelated_matching_draft = Expense(
        amount=Decimal("100.00"),
        occurred_at=ts,
        description="unrelated upi draft",
        source="voice",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.DRAFT.value,
        transaction_type=TransactionType.EXPENSE.value,
    )
    db_session.add_all(
        [
            review_row,
            cash_draft,
            wrong_amount_draft,
            wrong_type_draft,
            unrelated_matching_draft,
        ]
    )
    db_session.flush()

    # GET /review should only surface matching amount, non-cash, same transaction_type
    queue = client.get("/review")
    assert queue.status_code == 200
    items = queue.json()
    assert len(items) == 1
    assert [c["id"] for c in items[0]["candidates"]] == [str(unrelated_matching_draft.id)]

    # Reject cash draft merge -> 400
    resp_cash = client.post(
        f"/review/{review_row.id}/resolve",
        json={"action": "merge", "target_draft_id": str(cash_draft.id)},
    )
    assert resp_cash.status_code == 400

    # Reject amount mismatch -> 400
    resp_amt = client.post(
        f"/review/{review_row.id}/resolve",
        json={"action": "merge", "target_draft_id": str(wrong_amount_draft.id)},
    )
    assert resp_amt.status_code == 400

    # Reject transaction_type mismatch -> 400
    resp_type = client.post(
        f"/review/{review_row.id}/resolve",
        json={"action": "merge", "target_draft_id": str(wrong_type_draft.id)},
    )
    assert resp_type.status_code == 400

    # keep_both without target_draft_id must NOT verify unrelated_matching_draft
    resp_keep = client.post(
        f"/review/{review_row.id}/resolve",
        json={"action": "keep_both"},
    )
    assert resp_keep.status_code == 200
    assert resp_keep.json()["verified_ids"] == [str(review_row.id)]

    db_session.refresh(unrelated_matching_draft)
    assert unrelated_matching_draft.status == ExpenseStatus.DRAFT.value


def test_expenses_parent_transaction_id_validation(client: TestClient) -> None:
    non_split = client.post(
        "/expenses",
        json={
            "amount": "200.00",
            "occurred_at": _utc(2026, 12, 20, 10, 0).isoformat(),
            "description": "Solo meal",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "expense",
            "is_split": False,
        },
    ).json()
    deleted_split = client.post(
        "/expenses",
        json={
            "amount": "500.00",
            "occurred_at": _utc(2026, 12, 20, 10, 0).isoformat(),
            "description": "Deleted split",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "expense",
            "is_split": True,
        },
    ).json()
    assert client.patch(
        f"/expenses/{deleted_split['id']}", json={"is_deleted": True}
    ).status_code == 200

    valid_split = client.post(
        "/expenses",
        json={
            "amount": "800.00",
            "occurred_at": _utc(2026, 12, 20, 10, 0).isoformat(),
            "description": "Valid split",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "expense",
            "is_split": True,
        },
    ).json()

    split_income = client.post(
        "/expenses",
        json={
            "amount": "400.00",
            "occurred_at": _utc(2026, 12, 20, 10, 0).isoformat(),
            "description": "Split non-expense",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "income",
            "is_split": True,
        },
    ).json()

    # POST with non-expense split parent -> 400
    assert (
        client.post(
            "/expenses",
            json={
                "amount": "100.00",
                "occurred_at": _utc(2026, 12, 20, 11, 0).isoformat(),
                "description": "Payback",
                "source": "manual",
                "payment_mode": "upi",
                "status": "verified",
                "transaction_type": "reimbursement",
                "parent_transaction_id": split_income["id"],
            },
        ).status_code
        == 400
    )

    # POST with non-split parent -> 400
    assert (
        client.post(
            "/expenses",
            json={
                "amount": "100.00",
                "occurred_at": _utc(2026, 12, 20, 11, 0).isoformat(),
                "description": "Payback",
                "source": "manual",
                "payment_mode": "upi",
                "status": "verified",
                "transaction_type": "reimbursement",
                "parent_transaction_id": non_split["id"],
            },
        ).status_code
        == 400
    )

    # POST with deleted split parent -> 400
    assert (
        client.post(
            "/expenses",
            json={
                "amount": "100.00",
                "occurred_at": _utc(2026, 12, 20, 11, 0).isoformat(),
                "description": "Payback",
                "source": "manual",
                "payment_mode": "upi",
                "status": "verified",
                "transaction_type": "reimbursement",
                "parent_transaction_id": deleted_split["id"],
            },
        ).status_code
        == 400
    )

    # POST with valid split parent -> 201
    payback = client.post(
        "/expenses",
        json={
            "amount": "200.00",
            "occurred_at": _utc(2026, 12, 20, 11, 0).isoformat(),
            "description": "Payback",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "reimbursement",
            "parent_transaction_id": valid_split["id"],
        },
    )
    assert payback.status_code == 201

    # PATCH self-link -> 400
    assert (
        client.patch(
            f"/expenses/{valid_split['id']}",
            json={"parent_transaction_id": valid_split["id"]},
        ).status_code
        == 400
    )

    # PATCH non-split parent -> 400
    assert (
        client.patch(
            f"/expenses/{payback.json()['id']}",
            json={"parent_transaction_id": non_split["id"]},
        ).status_code
        == 400
    )

    # PATCH deleted split parent -> 400
    assert (
        client.patch(
            f"/expenses/{payback.json()['id']}",
            json={"parent_transaction_id": deleted_split["id"]},
        ).status_code
        == 400
    )

    # PATCH non-expense split parent -> 400
    assert (
        client.patch(
            f"/expenses/{payback.json()['id']}",
            json={"parent_transaction_id": split_income["id"]},
        ).status_code
        == 400
    )


def test_expenses_child_invariants_and_block_unsplit_with_children(
    client: TestClient,
) -> None:
    parent = client.post(
        "/expenses",
        json={
            "amount": "1000.00",
            "occurred_at": _utc(2026, 12, 20, 10, 0).isoformat(),
            "description": "Group dinner",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "expense",
            "is_split": True,
        },
    ).json()

    # POST: child with is_split=True and parent_transaction_id -> 400
    assert (
        client.post(
            "/expenses",
            json={
                "amount": "300.00",
                "occurred_at": _utc(2026, 12, 20, 11, 0).isoformat(),
                "description": "Split child",
                "source": "manual",
                "payment_mode": "upi",
                "status": "verified",
                "transaction_type": "reimbursement",
                "is_split": True,
                "parent_transaction_id": parent["id"],
            },
        ).status_code
        == 400
    )

    # POST: child with transaction_type="expense" and parent_transaction_id -> 400
    assert (
        client.post(
            "/expenses",
            json={
                "amount": "300.00",
                "occurred_at": _utc(2026, 12, 20, 11, 0).isoformat(),
                "description": "Expense child",
                "source": "manual",
                "payment_mode": "upi",
                "status": "verified",
                "transaction_type": "expense",
                "is_split": False,
                "parent_transaction_id": parent["id"],
            },
        ).status_code
        == 400
    )

    # Create valid reimbursement child linked to parent
    child = client.post(
        "/expenses",
        json={
            "amount": "300.00",
            "occurred_at": _utc(2026, 12, 20, 11, 0).isoformat(),
            "description": "Valid payback",
            "source": "manual",
            "payment_mode": "upi",
            "status": "verified",
            "transaction_type": "reimbursement",
            "parent_transaction_id": parent["id"],
        },
    )
    assert child.status_code == 201
    child_id = child.json()["id"]

    # PATCH: flipping child to is_split=True or transaction_type="expense" -> 400
    assert (
        client.patch(f"/expenses/{child_id}", json={"is_split": True}).status_code
        == 400
    )
    assert (
        client.patch(
            f"/expenses/{child_id}", json={"transaction_type": "expense"}
        ).status_code
        == 400
    )

    # PATCH: flipping parent is_split=False while active child exists -> 400
    assert (
        client.patch(f"/expenses/{parent['id']}", json={"is_split": False}).status_code
        == 400
    )

    # Soft-delete child, then parent can flip is_split=False -> 200
    assert (
        client.patch(f"/expenses/{child_id}", json={"is_deleted": True}).status_code
        == 200
    )
    assert (
        client.patch(f"/expenses/{parent['id']}", json={"is_split": False}).status_code
        == 200
    )


def test_oversized_pdf_and_voice_uploads_return_413(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.routes import expenses as expenses_route
    from app.api.routes import imports as imports_route

    assert imports_route.MAX_PDF_UPLOAD_BYTES == 20 * 1024 * 1024
    assert expenses_route.MAX_AUDIO_UPLOAD_BYTES == 15 * 1024 * 1024

    monkeypatch.setattr(imports_route, "MAX_PDF_UPLOAD_BYTES", 16)
    monkeypatch.setattr(expenses_route, "MAX_AUDIO_UPLOAD_BYTES", 16)

    pdf_called = False
    voice_called = False

    def fail_if_pdf_called(data: bytes, filename: str) -> ParsedPdfBatch:
        nonlocal pdf_called
        pdf_called = True
        return ParsedPdfBatch(rows=[])

    def fail_if_voice_called(data: bytes, filename: str) -> list[ParsedVoiceExpense]:
        nonlocal voice_called
        voice_called = True
        return []

    app.dependency_overrides[get_pdf_parser] = lambda: fail_if_pdf_called
    app.dependency_overrides[get_voice_parser] = lambda: fail_if_voice_called

    pdf_resp = client.post(
        "/imports/pdf",
        files={"file": ("big.pdf", b"x" * 17, "application/pdf")},
    )
    assert pdf_resp.status_code == 413
    assert pdf_called is False

    voice_resp = client.post(
        "/expenses/voice",
        files={"file": ("big.wav", b"x" * 17, "audio/wav")},
    )
    assert voice_resp.status_code == 413
    assert voice_called is False


def test_review_resolve_keep_both_rejects_self_target_draft_id(
    client: TestClient, db_session: Session
) -> None:
    review_row = Expense(
        amount=Decimal("150.00"),
        occurred_at=_utc(2026, 12, 22, 12, 0),
        description="UPI CAFE",
        utr_id="UTR_SELF_KEEP_BOTH",
        source="pdf_phonepe",
        payment_mode=PaymentMode.UPI.value,
        status=ExpenseStatus.NEEDS_REVIEW.value,
        transaction_type=TransactionType.EXPENSE.value,
    )
    db_session.add(review_row)
    db_session.flush()

    resp = client.post(
        f"/review/{review_row.id}/resolve",
        json={"action": "keep_both", "target_draft_id": str(review_row.id)},
    )
    assert resp.status_code == 400
    db_session.refresh(review_row)
    assert review_row.status == ExpenseStatus.NEEDS_REVIEW.value

