from datetime import datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ml.features import MERCHANT_CATEGORIES

MerchantCategory = Literal[tuple(MERCHANT_CATEGORIES)]


class Transaction(BaseModel):
    model_config = ConfigDict(extra="ignore")

    txn_id: str = Field(default_factory=lambda: str(uuid4()))
    timestamp: datetime | None = None
    card_id: str = "manual"
    merchant: str = ""
    city: str = ""
    merchant_category: MerchantCategory
    amount: float = Field(gt=0, le=10_000_000)
    hour: int = Field(ge=0, le=23)
    distance_from_home_km: float = Field(ge=0, le=25_000)
    card_present: bool
    is_foreign: bool
    minutes_since_last_txn: float = Field(ge=0)
    txn_count_24h: int = Field(ge=0, le=1000)
    amount_to_avg_ratio: float = Field(ge=0)


class Prediction(BaseModel):
    txn_id: str
    fraud_probability: float
    is_fraud: bool
    risk_signals: list[str]
    model_version: str
    latency_ms: float
    served_by: str
