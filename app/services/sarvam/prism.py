from typing import Optional
from sarvamai import SarvamAI
from app.services.sarvam.client import get_sarvam_client
def identify_language(text: str) -> Optional[str]:
    client = get_sarvam_client()
    resp = client.text.identify_language(input=text)
    return getattr(resp, "language", None)
def translate_text(
    text: str,
    source_language_code: str = "auto",
    target_language_code: str = "en-IN",
    mode: str = "formal",
) -> str:
    client = get_sarvam_client()
    resp = client.text.translate(
        input=text,
        source_language_code=source_language_code,
        target_language_code=target_language_code,
        mode=mode,
    )
    return getattr(resp, "text", str(resp))
def transliterate_text(
    text: str,
    source_language_code: str = "auto",
    target_language_code: str = "en-IN",
) -> str:
    client = get_sarvam_client()
    resp = client.text.transliterate(
        input=text,
        source_language_code=source_language_code,
        target_language_code=target_language_code,
    )
    return getattr(resp, "text", str(resp))
