from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    model_config = ConfigDict(protected_namespaces=())   # allow fields named model_*


class Point(ApiModel):
    target_ts: datetime
    predicted_kw: float = Field(ge=0)


class HistoryPoint(ApiModel):
    ts_start: datetime
    load_kw: float = Field(ge=0)
    is_estimated: bool = False


class Forecast(ApiModel):
    feeder_id: str
    model_version: str
    issued_at: datetime
    source: Literal["database", "on_demand"]
    degraded: bool = False
    notes: list[str] = Field(default_factory=list)
    history: list[HistoryPoint] = Field(default_factory=list)
    points: list[Point]


class SummaryItem(ApiModel):
    feeder_id: str
    peak_kw: float = Field(ge=0)
    peak_ts: datetime
    energy_kwh: float = Field(ge=0)


class ForecastSummary(ApiModel):
    day: date | None
    model_version: str
    items: list[SummaryItem]
    unavailable: list[str] = Field(default_factory=list)


class AccuracyMetrics(ApiModel):
    wape: float
    rmse: float
    mae: float


class Accuracy(ApiModel):
    feeder_id: str
    window: str
    n_hours: int
    wape: float
    rmse: float
    mae: float
    baselines: dict[str, AccuracyMetrics]
    model_version: str


class ModelInfo(ApiModel):
    model_version: str
    data_version: str | None
    source: str
    loaded_at: datetime
    L: int
    H: int
    feeders: list[str]
    split: dict | None = None
