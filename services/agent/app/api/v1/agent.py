from typing import Optional
from fastapi import APIRouter, Body, Depends, HTTPException, Request

from app.core.security import require_role
from app.schemas.agent import (
    BriefingIn,
    BriefingOut,
    ComplaintIn,
    DecisionIn,
    RunDetailOut,
    RunListOut,
    RunOut,
)
from app.services.triage_service import TriageService

router = APIRouter(tags=["agent"])


def _get_service(request: Request) -> TriageService:
    svc = getattr(request.app.state, "triage_service", None)
    if svc is None:
        raise HTTPException(status_code=503, detail="Agent service is not initialized")
    return svc


def _to_run_out(r: dict) -> RunOut:
    return RunOut(
        run_id=r["run_id"],
        status=r["status"],
        priority_score=r["priority_score"],
        priority_tier=r.get("priority_tier"),
        feeder_id=r.get("feeder_id"),
        fault_type=r.get("fault_type"),
        escalated=bool(r.get("escalated", False)),
        degraded_sources=r.get("degraded_sources", []),
        plan=r.get("plan"),
        dispatch_action=r.get("dispatch_action"),
        created_at=r.get("created_at"),
    )


def _to_run_detail(r: dict) -> RunDetailOut:
    return RunDetailOut(
        run_id=r["run_id"],
        status=r["status"],
        priority_score=r["priority_score"],
        priority_tier=r.get("priority_tier"),
        steps=r.get("steps", []),
        plan=r.get("plan", {}),
        priority_breakdown=r.get("priority_breakdown", {}),
        degraded_sources=r.get("degraded_sources", []),
        dispatch_action=r.get("dispatch_action"),
    )


@router.post("/triage", response_model=RunOut, status_code=202)
def start_triage(
    body: ComplaintIn,
    request: Request,
    user: dict = Depends(require_role("operator", "admin")),
):
    svc = _get_service(request)
    req_id = getattr(request.state, "request_id", "unknown")
    run = svc.run_triage(
        complaint=body,
        actor=user["username"],
        bearer_token=user.get("token"),
        request_id=req_id,
    )
    return _to_run_out(run)


@router.get("/runs", response_model=RunListOut)
@router.get("/triage", response_model=RunListOut)
def list_runs(
    request: Request,
    status: Optional[str] = None,
    user: dict = Depends(require_role("operator", "admin")),
):
    svc = _get_service(request)
    runs = svc.repo.list_runs(status=status)
    return RunListOut(items=[_to_run_out(r) for r in runs])


@router.get("/runs/{run_id}", response_model=RunDetailOut)
@router.get("/triage/{run_id}", response_model=RunDetailOut)
def get_run_detail(
    run_id: str,
    request: Request,
    user: dict = Depends(require_role("operator", "admin")),
):
    svc = _get_service(request)
    run = svc.repo.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Unknown triage run: {run_id}")
    return _to_run_detail(run)


@router.post("/triage/{run_id}/approve", response_model=RunOut)
@router.post("/runs/{run_id}/approve", response_model=RunOut)
def approve_or_reject_run(
    run_id: str,
    request: Request,
    body: Optional[DecisionIn] = Body(default=None),
    user: dict = Depends(require_role("operator", "admin")),
):
    svc = _get_service(request)
    dec = body or DecisionIn(decision="approve")
    req_id = getattr(request.state, "request_id", "unknown")
    try:
        run = svc.decide_triage(
            run_id=run_id,
            decision=dec.decision,
            actor=user["username"],
            approved_by=dec.approved_by,
            notes=dec.notes,
            crew_id=dec.crew_id,
            request_id=req_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not run:
        raise HTTPException(status_code=404, detail=f"Unknown triage run: {run_id}")
    return _to_run_out(run)


@router.post("/briefing", response_model=BriefingOut)
def morning_briefing(
    request: Request,
    body: Optional[BriefingIn] = Body(default=None),
    user: dict = Depends(require_role("operator", "admin")),
):
    svc = _get_service(request)
    req_id = getattr(request.state, "request_id", "unknown")
    res = svc.build_briefing(
        zone=body.zone if body else None,
        bearer_token=user.get("token"),
        request_id=req_id,
    )
    return BriefingOut(**res)
