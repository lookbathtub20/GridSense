from datetime import datetime
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


FaultType = Literal[
    "safety_hazard",
    "transformer_overload",
    "feeder_outage",
    "voltage_fluctuation",
    "single_premise_outage",
    "meter_tamper",
    "billing",
    "service_request",
    "acknowledgement",
    "unknown",
]

PriorityTier = Literal["P1_CRITICAL", "P2_HIGH", "P3_MEDIUM", "P4_LOW"]


class ComplaintIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    consumer_ref: Optional[str] = Field(default=None, max_length=120)
    area_text: Optional[str] = Field(default=None, max_length=255)
    channel: Optional[str] = Field(default="call_center", max_length=64)


class ComplaintExtraction(BaseModel):
    feeder_id: Optional[str] = None
    fault_type: FaultType = "unknown"
    location: Optional[str] = None
    meter_id: Optional[str] = None
    safety_hazards: list[str] = Field(default_factory=list)
    is_life_safety_hazard: bool = False
    critical_facility: bool = False
    affected_scope: Literal["feeder", "street", "single_premise", "unknown"] = "unknown"
    injection_detected: bool = False
    sanitized_summary: str


class StepTrace(BaseModel):
    step_no: int
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    ts: datetime


class PriorityBreakdown(BaseModel):
    priority_tier: PriorityTier
    priority_score: float
    safety_hazard_points: float
    critical_load_points: float
    outage_overlap_points: float
    scope_density_points: float
    rationale: list[str] = Field(default_factory=list)


class DispatchActionOut(BaseModel):
    action_id: str
    run_id: str
    crew_id: str
    feeder_id: Optional[str] = None
    priority_tier: str
    approved_by: str
    notes: Optional[str] = None
    dispatched_at: str


class RunOut(BaseModel):
    run_id: str
    status: str
    priority_score: float
    priority_tier: Optional[str] = None
    feeder_id: Optional[str] = None
    fault_type: Optional[str] = None
    escalated: bool = False
    degraded_sources: list[str] = Field(default_factory=list)
    plan: Optional[dict[str, Any]] = None
    dispatch_action: Optional[DispatchActionOut] = None
    created_at: Optional[str] = None


class RunListOut(BaseModel):
    items: list[RunOut]


class RunDetailOut(BaseModel):
    run_id: str
    status: str
    priority_score: float = 0.0
    priority_tier: Optional[str] = None
    steps: list[StepTrace] = Field(default_factory=list)
    plan: dict[str, Any] = Field(default_factory=dict)
    priority_breakdown: dict[str, Any] = Field(default_factory=dict)
    degraded_sources: list[str] = Field(default_factory=list)
    dispatch_action: Optional[DispatchActionOut] = None


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"] = "approve"
    approved_by: Optional[str] = Field(default=None, max_length=120)
    notes: Optional[str] = Field(default=None, max_length=1000)
    crew_id: Optional[str] = Field(default=None, max_length=32)


class BriefingIn(BaseModel):
    zone: Optional[str] = None


class BriefingOut(BaseModel):
    text: str
    sources: list[str] = Field(default_factory=list)
