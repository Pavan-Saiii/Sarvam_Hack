from sarvamai import SarvamAI

from app.core.config import get_settings


class SarvamServiceError(Exception):
    """Base exception for Sarvam AI wrapper and upstream API failures."""


class SarvamAPIError(SarvamServiceError):
    """Raised when an upstream Sarvam API request fails."""


def get_sarvam_client() -> SarvamAI:
    settings = get_settings()
    return SarvamAI(api_subscription_key=settings.sarvam_api_key)
