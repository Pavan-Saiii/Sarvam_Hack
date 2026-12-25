from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator

from app.schemas.expense import ParsedPdfRow, ParsedVoiceExpense
