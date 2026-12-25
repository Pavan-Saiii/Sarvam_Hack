from typing import Tuple
from sarvamai import SarvamAI
from app.services.sarvam.client import get_sarvam_client
def transcribe_audio(
    file: bytes | str,
    language_code: str = "en-IN",
    mode: str = "transcribe",
) -> Tuple[str, str | None]:
    client = get_sarvam_client()
    resp = client.speech_to_text.transcribe(
        file=file,
        language_code=language_code,
        mode=mode,
        model="saaras:v3",
    )
    transcript = getattr(resp, "text", str(resp))
    detected_language = getattr(resp, "language", None)
    return transcript, detected_language
def translate_audio(
    file: bytes | str,
    prompt: str | None = None,
) -> Tuple[str, str | None]:
    client = get_sarvam_client()
    resp = client.speech_to_text.translate(
        file=file,
        prompt=prompt,
    )
    transcript = getattr(resp, "text", str(resp))
    detected_language = getattr(resp, "language", None)
    return transcript, detected_language
