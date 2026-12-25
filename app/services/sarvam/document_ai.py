from typing import List
from io import BytesIO
from sarvamai import SarvamAI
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

def parse_pdf_to_rows(raw_result: dict | List[dict]) -> List[ParsedPdfRow]:
    rows: List[ParsedPdfRow] = []
    if isinstance(raw_result, list):
        for item in raw_result:
            rows.append(ParsedPdfRow(**item))
    elif isinstance(raw_result, dict):
        for item in raw_result.get("data", []):
            rows.append(ParsedPdfRow(**item))
    return rows
