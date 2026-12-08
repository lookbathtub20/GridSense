from datetime import datetime
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field
 
class AnomalyOut(BaseModel):
    meter_id: str
    score: float
    rank: int
    reasons: list[str]
    model_version: str
    run_id: str
    scored_at: datetime
    feeder_id: Optional[str] = None
    category: Optional[str] = None
    inspection_status: str = "pending"


class AnomalyListOut(BaseModel):
    items: list[AnomalyOut]
    model_version: str
    run_id: Optional[str] = None
    scored_at: Optional[datetime] = None
    latest_reading_ts: Optional[datetime] = None
    data_stale: bool = False
    categories: list[str] = Field(default_factory=list)
 
class AnomalyDetailOut(BaseModel):
    meter_id: str
    feeder_id: str
    category: str
    history_kwh: list[float]
    peer_band_kwh: list[float]
    features: dict[str, Any]
 
class FeedbackIn(BaseModel):
    outcome: Literal["confirmed", "false_positive", "no_issue", "access_denied"]
    inspector: str = Field(min_length=1)
    notes: Optional[str] = None
 
class FeedbackOut(BaseModel):
    inspection_id: str
    status: str
