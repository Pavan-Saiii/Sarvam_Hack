from functools import lru_cache

from sarvamai import SarvamAI

from app.core.config import get_settings


class SarvamServiceError(Exception):
    """Base exception for Sarvam AI wrapper and upstream API failures."""


class SarvamAPIError(SarvamServiceError):
    """Raised when an upstream Sarvam API request fails."""


@lru_cache(maxsize=4)
def _build_sarvam_client(api_key: str) -> SarvamAI:
    return SarvamAI(api_subscription_key=api_key)


def get_sarvam_client() -> SarvamAI:
    api_key = get_settings().sarvam_api_key.strip()
    if not api_key:
        raise SarvamServiceError(
            "SARVAM_API_KEY is not configured. Set it in .env before calling Sarvam APIs."
        )
    return _build_sarvam_client(api_key)
