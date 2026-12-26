from typing import Tuple

import httpx
from sarvamai.core.api_error import ApiError

from app.services.sarvam.client import SarvamAPIError, get_sarvam_client


def transcribe_audio(
    file: bytes | str | tuple,
    language_code: str = "unknown",
    mode: str = "translate",
) -> Tuple[str, str | None]:
    client = get_sarvam_client()
    try:
        resp = client.speech_to_text.transcribe(
            file=file,
            language_code=language_code,
            mode=mode,
            model="saaras:v4",
        )
    except (ApiError, httpx.HTTPError) as exc:
        raise SarvamAPIError(f"Sarvam speech_to_text.transcribe failed: {exc}") from exc
    transcript = resp.transcript
    detected_language = resp.language_code
    return transcript, detected_language


def translate_audio(
    file: bytes | str | tuple,
    prompt: str | None = None,
) -> Tuple[str, str | None]:
    client = get_sarvam_client()
    try:
        resp = client.speech_to_text.translate(
            file=file,
            prompt=prompt,
        )
    except (ApiError, httpx.HTTPError) as exc:
        raise SarvamAPIError(f"Sarvam speech_to_text.translate failed: {exc}") from exc
    transcript = resp.transcript
    detected_language = resp.language_code
    return transcript, detected_language