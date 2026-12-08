from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.core.security import require_roles
from app.schemas.forecast import Accuracy, Forecast, ForecastSummary
from app.services.forecast_service import ForecastService

router = APIRouter(prefix="/forecast", tags=["forecast"])


def get_service(request: Request) -> ForecastService:
    return request.app.state.service


# NOTE: /summary must be declared BEFORE /{feeder_id}, otherwise "summary" is captured as a feeder id.
@router.get("/summary", response_model=ForecastSummary)
def forecast_summary(day: date | None = None, svc: ForecastService = Depends(get_service),
                     user=Depends(require_roles("operator"))):
    return svc.summary(day)


@router.get("/{feeder_id}", response_model=Forecast)
def get_forecast(feeder_id: str, horizon: Annotated[int, Query(ge=1, le=24)] = 24,
                 svc: ForecastService = Depends(get_service), user=Depends(require_roles("operator"))):
    # plain def: inference is CPU-bound, so FastAPI runs it in the thread pool
    return svc.get_forecast(feeder_id, horizon)


@router.get("/{feeder_id}/accuracy", response_model=Accuracy)
def get_accuracy(feeder_id: str, window: Annotated[str, Query(pattern=r"^\d{1,3}[dh]$")] = "7d",
                 svc: ForecastService = Depends(get_service), user=Depends(require_roles("operator", "planner"))):
    return svc.accuracy(feeder_id, window)
