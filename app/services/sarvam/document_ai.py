import logging
import re
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from io import BytesIO
from typing import Any, List

import httpx
from pydantic import ValidationError
from sarvamai.core.api_error import ApiError

logger = logging.getLogger(__name__)

from app.core.timezone import IST, UTC
from app.schemas.ingestion import ParsedPdfRow
from app.services.sarvam.client import SarvamServiceError, get_sarvam_client

_TERMINAL_SUCCESS_STATUSES = frozenset({"completed", "partially_completed"})
_TERMINAL_FAILURE_STATUSES = frozenset({"failed", "rejected", "error"})

_TOTAL_DEBITS_PATTERNS = (
    re.compile(
        r"total\s+debits?(?:\s+amount)?(?:\s*\(\d+\))?\s*[:\-]?\s*(?:₹|rs\.?|inr)?\s*([\d,]+(?:\.\d{1,2})?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"total\s+paid(?:\s*\(\d+\))?\s*[:\-]?\s*(?:₹|rs\.?|inr)?\s*([\d,]+(?:\.\d{1,2})?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"debits?\s*\(\d+\)\s*[:\-]?\s*(?:₹|rs\.?|inr)?\s*([\d,]+(?:\.\d{1,2})?)",
        re.IGNORECASE,
    ),
)


class DocumentAIError(SarvamServiceError):
    pass


def _normalize_doc_ai_files(
    file: BytesIO | bytes | str | tuple | list,
    filename: str | None = None,
    content_type: str = "application/pdf",
) -> list[Any]:
    if isinstance(file, list):
        return file
    if isinstance(file, tuple):
        return [file]
    if filename:
        return [(filename, file, content_type)]
    return [file]


def create_upload_url(filename: str, content_type: str = "application/pdf") -> dict:
    client = get_sarvam_client()
    try:
        resp = client.doc_ai.create_upload_url(filename=filename, content_type=content_type)
    except (ApiError, httpx.HTTPError) as exc:
        raise DocumentAIError(f"Document AI create_upload_url failed: {exc}") from exc
    return resp.model_dump()


def parse_document(
    file: BytesIO | bytes | str | tuple | list | None = None,
    *,
    filename: str | None = None,
    upload_ids: str | None = None,
    idempotency_key: str | None = None,
) -> dict:
    if upload_ids is None and file is None:
        raise ValueError("Either 'file' or 'upload_ids' must be provided.")
    if upload_ids is not None and file is not None:
        raise ValueError("Provide either 'file' or 'upload_ids', not both.")

    client = get_sarvam_client()
    kwargs: dict[str, Any] = {}
    if idempotency_key is not None:
        kwargs["idempotency_key"] = idempotency_key
    if upload_ids is not None:
        kwargs["upload_ids"] = upload_ids
    else:
        kwargs["file"] = _normalize_doc_ai_files(file, filename=filename)

    try:
        resp = client.doc_ai.parse(**kwargs)
    except (ApiError, httpx.HTTPError) as exc:
        raise DocumentAIError(f"Document AI parse failed: {exc}") from exc
    return resp.model_dump()


def extract_document(
    file: BytesIO | bytes | str | tuple | list | None = None,
    *,
    filename: str | None = None,
    upload_ids: str | None = None,
    idempotency_key: str | None = None,
    schema: str | None = None,
) -> dict:
    if upload_ids is None and file is None:
        raise ValueError("Either 'file' or 'upload_ids' must be provided.")
    if upload_ids is not None and file is not None:
        raise ValueError("Provide either 'file' or 'upload_ids', not both.")

    client = get_sarvam_client()
    kwargs: dict[str, Any] = {}
    if idempotency_key is not None:
        kwargs["idempotency_key"] = idempotency_key
    if schema is not None:
        kwargs["schema"] = schema
    if upload_ids is not None:
        kwargs["upload_ids"] = upload_ids
    else:
        kwargs["file"] = _normalize_doc_ai_files(file, filename=filename)

    try:
        resp = client.doc_ai.extract(**kwargs)
    except (ApiError, httpx.HTTPError) as exc:
        raise DocumentAIError(f"Document AI extract failed: {exc}") from exc
    return resp.model_dump()


def get_job_status(job_id: str, run_id: str | None = None) -> dict:
    client = get_sarvam_client()
    try:
        resp = client.doc_ai.get_status(job_id=job_id, run_id=run_id)
    except (ApiError, httpx.HTTPError) as exc:
        raise DocumentAIError(f"Document AI get_status failed: {exc}") from exc
    return resp.model_dump()


def get_job_results(
    job_id: str,
    format: str = "json",
    include: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    run_id: str | None = None,
) -> dict:
    client = get_sarvam_client()
    try:
        resp = client.doc_ai.get_results(
            job_id=job_id,
            format=format,
            include=include,
            limit=limit,
            cursor=cursor,
            run_id=run_id,
        )
    except (ApiError, httpx.HTTPError) as exc:
        raise DocumentAIError(f"Document AI get_results failed: {exc}") from exc
    return resp.model_dump()


def wait_for_job_results(
    job_id: str,
    *,
    timeout_seconds: float = 120.0,
    poll_interval: float = 1.0,
) -> dict:
    """Poll Document AI job status until completion and return parsed results."""
    deadline = time.monotonic() + timeout_seconds
    while True:
        status_resp = get_job_status(job_id=job_id)
        status = str(status_resp.get("status", "")).strip().lower()
        if status in _TERMINAL_SUCCESS_STATUSES:
            result = get_job_results(job_id=job_id)
            seen_cursors: set[str] = set()
            while True:
                pagination = result.get("pagination")
                if not isinstance(pagination, dict) or not pagination.get("has_more"):
                    break
                next_cursor = pagination.get("next_cursor")
                if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
                    break
                seen_cursors.add(next_cursor)
                next_page = get_job_results(job_id=job_id, cursor=next_cursor)
                next_docs = next_page.get("documents")
                if isinstance(next_docs, list):
                    existing_docs = result.get("documents")
                    if isinstance(existing_docs, list):
                        existing_docs.extend(next_docs)
                    else:
                        result["documents"] = list(next_docs)
                result["pagination"] = next_page.get("pagination")
            return result
        if status in _TERMINAL_FAILURE_STATUSES:
            raise DocumentAIError(
                f"Document AI job {job_id} failed with status: {status}"
            )
        if time.monotonic() >= deadline:
            raise DocumentAIError(
                f"Document AI job {job_id} timed out after {timeout_seconds}s "
                f"(last status: {status or 'unknown'})"
            )
        time.sleep(poll_interval)


def parse_pdf_document(
    file: BytesIO | bytes | str,
    filename: str = "statement.pdf",
    *,
    timeout_seconds: float = 120.0,
    poll_interval: float = 1.0,
) -> dict:
    """Submit a PDF to Document AI, poll until completion, and return results."""
    start_resp = parse_document(file=file, filename=filename)
    job_id = start_resp.get("job_id")
    if not job_id:
        raise DocumentAIError(
            f"Document AI parse response did not include a job_id: {start_resp}"
        )
    return wait_for_job_results(
        job_id,
        timeout_seconds=timeout_seconds,
        poll_interval=poll_interval,
    )


class _TableHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self._rows: List[List[str]] = []
        self._current_row: List[str] = []
        self._current_cell: List[str] = []
        self._in_cell = False
        self._in_row = False
        self._in_table = False

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._in_table = True
        elif self._in_table and tag == "tr":
            self._in_row = True
            self._current_row = []
        elif self._in_row and tag in ("td", "th"):
            self._in_cell = True
            self._current_cell = []
        elif tag == "br" and self._in_cell:
            self._current_cell.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag == "br" and self._in_cell:
            self._current_cell.append("\n")

    def handle_endtag(self, tag):
        if tag == "table":
            self._in_table = False
        elif self._in_table and tag == "tr":
            self._in_row = False
            if self._current_row:
                self._rows.append(self._current_row)
        elif self._in_row and tag in ("td", "th"):
            self._in_cell = False
            self._current_row.append("".join(self._current_cell).strip())

    def handle_data(self, data):
        if self._in_cell:
            self._current_cell.append(data)


def _parse_phonepe_date(text: str) -> datetime | None:
    if not text:
        return None
    # Normalize whitespace: replace newlines/carriage returns with spaces, collapse multiple spaces
    text = text.replace("\n", " ").replace("\r", " ")
    text = " ".join(text.split())
    # Ensure AM/PM are uppercase for strptime compatibility
    text = text.replace("am", "AM").replace("pm", "PM")
    formats = [
        "%b %d, %Y %I:%M:%S %p",
        "%b %d, %Y %I:%M %p",
        "%b %d, %Y",
        "%d %b, %Y %I:%M:%S %p",
        "%d %b, %Y %I:%M %p",
        "%d %b, %Y",
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(text, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=IST)
            return dt.astimezone(UTC)
        except ValueError:
            continue
    return None


_FULL_AMOUNT_RE = re.compile(
    r"^\s*"
    r"(?:(?:₹|rs\.?|inr)\s*)?"
    r"(?P<number>"
    r"(?:\d{1,3}(?:(?:,\s*|\s)\d{3})+|\d{1,2}(?:(?:,\s*|\s)\d{2})*(?:,\s*|\s)\d{3}|\d+)(?:\.\d*)?"
    r"|\.\d+"
    r")"
    r"(?:\s*(?:dr\.?|cr\.?|inr|rs\.?|₹))?"
    r"\s*$",
    re.IGNORECASE,
)
_CENT = Decimal("0.01")


def _clean_amount(text: str) -> Decimal | None:
    if not text:
        return None
    match = _FULL_AMOUNT_RE.fullmatch(text)
    if not match:
        return None
    cleaned = re.sub(r"[,\s]+", "", match.group("number"))
    try:
        amt = Decimal(cleaned).quantize(_CENT)
        if amt <= 0:
            return None
        return amt
    except (InvalidOperation, ValueError):
        return None


def _extract_utr_id(text: str) -> str | None:
    if not text:
        return None
    m = re.search(r"UTR\s*No[:.\s]*([A-Za-z0-9]+)", text, re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.search(r"Transaction\s*ID[:.\s]*([A-Za-z0-9]+)", text, re.IGNORECASE)
    if m:
        return m.group(1)
    return None


def _transaction_type_from_type(type_text: str) -> str:
    t = type_text.strip().upper()
    if t == "DEBIT":
        return "expense"
    if t == "CREDIT":
        return "income"
    return "expense"


def _payment_mode_from_details(details: str) -> str:
    details_upper = details.upper()
    if "UPI" in details_upper or "PAID TO" in details_upper or "RECEIVED FROM" in details_upper:
        return "upi"
    return "unknown"


def _clean_description(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return text.strip()


def _parse_html_table(html_text: str) -> List[List[str]]:
    parser = _TableHTMLParser()
    try:
        parser.feed(html_text)
    except Exception:
        pass
    return parser._rows


def extract_statement_total_debits(raw_result: dict | List[dict]) -> Decimal | None:
    """Extract printed statement total debits if present in a Document AI payload."""
    if not isinstance(raw_result, dict):
        return None

    direct = raw_result.get("statement_total_debits")
    if direct is not None:
        if isinstance(direct, Decimal):
            return direct.quantize(_CENT) if direct > 0 else None
        return _clean_amount(str(direct))

    for document in raw_result.get("documents") or []:
        if not isinstance(document, dict):
            continue
        for page in document.get("pages") or []:
            if not isinstance(page, dict):
                continue
            for block in page.get("blocks") or []:
                if not isinstance(block, dict):
                    continue
                block_text = block.get("text") or ""
                if not block_text:
                    continue
                plain = re.sub(r"<[^>]+>", " ", block_text)
                plain = " ".join(plain.split())
                for pattern in _TOTAL_DEBITS_PATTERNS:
                    match = pattern.search(plain)
                    if match:
                        amt = _clean_amount(match.group(1))
                        if amt is not None:
                            return amt
    return None


def parse_pdf_to_rows_with_stats(
    raw_result: dict | List[dict],
) -> tuple[List[ParsedPdfRow], int]:
    """Parse Document AI results into rows and count skipped malformed rows."""
    rows: List[ParsedPdfRow] = []
    skipped_malformed_rows = 0
    if isinstance(raw_result, list):
        for item in raw_result:
            if not isinstance(item, dict):
                logger.warning("Skipping non-dict PDF row item: %r", item)
                skipped_malformed_rows += 1
                continue
            try:
                rows.append(ParsedPdfRow(**item))
            except ValidationError as exc:
                logger.warning("Skipping malformed PDF row: %s", exc)
                skipped_malformed_rows += 1
        return rows, skipped_malformed_rows
    if not isinstance(raw_result, dict):
        return rows, skipped_malformed_rows
    # Backwards compatibility: raw_result.get("data")
    if "data" in raw_result:
        for item in raw_result.get("data") or []:
            if not isinstance(item, dict):
                logger.warning("Skipping non-dict PDF row item: %r", item)
                skipped_malformed_rows += 1
                continue
            try:
                rows.append(ParsedPdfRow(**item))
            except ValidationError as exc:
                logger.warning("Skipping malformed PDF row: %s", exc)
                skipped_malformed_rows += 1
    # New path: documents -> pages -> blocks with HTML <table
    if "documents" in raw_result:
        for document in raw_result.get("documents") or []:
            if not isinstance(document, dict):
                continue
            for page in document.get("pages") or []:
                if not isinstance(page, dict):
                    continue
                for block in page.get("blocks") or []:
                    if not isinstance(block, dict):
                        continue
                    block_text = block.get("text") or ""
                    if "<table" not in block_text.lower():
                        continue
                    parsed_rows = _parse_html_table(block_text)
                    for parsed_row in parsed_rows:
                        if len(parsed_row) < 4:
                            continue
                        date_str = parsed_row[0].strip()
                        details = parsed_row[1].strip()
                        type_text = parsed_row[2].strip()
                        amount_text = parsed_row[3].strip()

                        amount = _clean_amount(amount_text)
                        if amount is None:
                            continue

                        occurred_at = _parse_phonepe_date(date_str)
                        if occurred_at is None:
                            continue

                        description = _clean_description(details)
                        if not description:
                            description = details[:100].strip()

                        utr_id = _extract_utr_id(details)
                        transaction_type = _transaction_type_from_type(type_text)
                        payment_mode = _payment_mode_from_details(details)

                        raw_text = " | ".join(parsed_row)

                        try:
                            rows.append(
                                ParsedPdfRow(
                                    amount=amount,
                                    occurred_at=occurred_at,
                                    description=description,
                                    utr_id=utr_id,
                                    source="pdf_phonepe",
                                    payment_mode=payment_mode,
                                    transaction_type=transaction_type,
                                    raw_text=raw_text,
                                )
                            )
                        except ValidationError as exc:
                            logger.warning(
                                "Skipping malformed OCR table row (%r): %s",
                                raw_text,
                                exc,
                            )
                            skipped_malformed_rows += 1
    return rows, skipped_malformed_rows


def parse_pdf_to_rows(raw_result: dict | List[dict]) -> List[ParsedPdfRow]:
    rows, _ = parse_pdf_to_rows_with_stats(raw_result)
    return rows
