from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field


class PipelineRun(BaseModel):
    run_id: str
    status: str
    started: datetime
    rows_in: int
    rows_quarantined: int


class PipelineStatusOut(BaseModel):
    runs: list[PipelineRun]
    bronze_blobs: dict[str, int] = Field(default_factory=dict)


class DriftItem(BaseModel):
    model: str
    feature: str
    psi: float
    status: str


class DriftReportOut(BaseModel):
    items: list[DriftItem]


class ModelItem(BaseModel):
    name: str
    champion: Optional[str] = None
    challenger: Optional[str] = None
    metric: Optional[float] = None


class ModelListOut(BaseModel):
    models: list[ModelItem]


class BronzeUploadOut(BaseModel):
    blob_path: str
    sha256_hash: str
    file_size_bytes: int
    status: str
    skipped: bool
