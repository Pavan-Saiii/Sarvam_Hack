from typing import Optional

import httpx
from sarvamai.core.api_error import ApiError

from app.services.sarvam.client import SarvamAPIError, get_sarvam_client


def identify_language(text: str) -> Optional[str]:
    client = get_sarvam_client()
    try:
        resp = client.text.identify_language(input=text)
    except (ApiError, httpx.HTTPError) as exc:
        raise SarvamAPIError(f"Sarvam identify_language failed: {exc}") from exc
    return getattr(resp, "language_code", None)


def translate_text(
    text: str,
    source_language_code: str = "auto",
    target_language_code: str = "en-IN",
    mode: str = "formal",
) -> str:
    client = get_sarvam_client()
    try:
        resp = client.text.translate(
            input=text,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
            mode=mode,
        )
    except (ApiError, httpx.HTTPError) as exc:
        raise SarvamAPIError(f"Sarvam translate_text failed: {exc}") from exc
    return getattr(resp, "translated_text", str(resp))


def transliterate_text(
    text: str,
    source_language_code: str = "auto",
    target_language_code: str = "en-IN",
) -> str:
    client = get_sarvam_client()
    try:
        resp = client.text.transliterate(
            input=text,
            source_language_code=source_language_code,
            target_language_code=target_language_code,
        )
    except (ApiError, httpx.HTTPError) as exc:
        raise SarvamAPIError(f"Sarvam transliterate_text failed: {exc}") from exc
    return getattr(resp, "transliterated_text", str(resp))
