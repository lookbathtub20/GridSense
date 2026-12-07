from datetime import datetime
from typing import Optional
from pydantic import BaseModel
 
class PipelineRun(BaseModel):
    run_id: str
    status: str
    started: datetime
    rows_in: int
    rows_quarantined: int
 
class PipelineStatusOut(BaseModel):
    runs: list[PipelineRun]
 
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
