import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import List
from io import BytesIO
from zoneinfo import ZoneInfo
from app.services.sarvam.client import get_sarvam_client
from app.schemas.expense import ParsedPdfRow

class DocumentAIError(Exception):
    pass

def create_upload_url(filename: str, content_type: str = "application/pdf") -> dict:
    client = get_sarvam_client()
    resp = client.doc_ai.create_upload_url(filename=filename, content_type=content_type)
    return resp.model_dump()

def parse_document(
    file: BytesIO | bytes | str,
    idempotency_key: str | None = None,
) -> dict:
    client = get_sarvam_client()
    resp = client.doc_ai.parse(
        file=file,
        idempotency_key=idempotency_key,
    )
    return resp.model_dump()

def extract_document(
    file: BytesIO | bytes | str,
    idempotency_key: str | None = None,
    schema: str | None = None,
) -> dict:
    client = get_sarvam_client()
    resp = client.doc_ai.extract(
        file=file,
        idempotency_key=idempotency_key,
        schema=schema,
    )
    return resp.model_dump()

def get_job_status(job_id: str, run_id: str | None = None) -> dict:
    client = get_sarvam_client()
    resp = client.doc_ai.get_status(job_id=job_id, run_id=run_id)
    return resp.model_dump()

def get_job_results(
    job_id: str,
    format: str = "json",
    include: str = "details",
    limit: int | None = None,
    cursor: str | None = None,
    run_id: str | None = None,
) -> dict:
    client = get_sarvam_client()
    resp = client.doc_ai.get_results(
        job_id=job_id,
        format=format,
        include=include,
        limit=limit,
        cursor=cursor,
        run_id=run_id,
    )
    return resp.model_dump()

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
        "%b %d, %Y %I:%M %p",
        "%b %d, %Y",
        "%d %b, %Y %I:%M %p",
        "%d %b, %Y",
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(text, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue
    return None

def _clean_amount(text: str) -> Decimal | None:
    if not text:
        return None
    cleaned = re.sub(r"[^\d.,]", "", text)
    cleaned = cleaned.replace(",", "")
    try:
        amt = Decimal(cleaned)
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
    text = re.sub(r"\bUTR\s*No[:.\s]*[A-Za-z0-9]+\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\bTransaction\s*ID[:.\s]*[A-Za-z0-9]+\b", "", text, flags=re.IGNORECASE)
    return text.strip()

def _parse_html_table(html_text: str) -> List[List[str]]:
    parser = _TableHTMLParser()
    try:
        parser.feed(html_text)
    except Exception:
        pass
    return parser._rows

def parse_pdf_to_rows(raw_result: dict | List[dict]) -> List[ParsedPdfRow]:
    rows: List[ParsedPdfRow] = []
    if isinstance(raw_result, list):
        for item in raw_result:
            rows.append(ParsedPdfRow(**item))
        return rows
    if not isinstance(raw_result, dict):
        return rows
    # Backwards compatibility: raw_result.get("data", [])
    if "data" in raw_result:
        for item in raw_result.get("data", []):
            rows.append(ParsedPdfRow(**item))
    # New path: documents -> pages -> blocks with HTML <table
    if "documents" in raw_result:
        for document in raw_result.get("documents", []):
            for page in document.get("pages", []):
                for block in page.get("blocks", []):
                    block_text = block.get("text", "")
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
    return rows
