from pathlib import Path

from sarvamai import SarvamAI
from app.core.config import get_settings


def get_sarvam_client() -> SarvamAI:
    settings = get_settings()
    return SarvamAI(api_subscription_key=settings.sarvam_api_key)
