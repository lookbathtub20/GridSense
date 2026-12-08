"""Step 3: Deterministic pure-Python priority scoring (P1_CRITICAL to P4_LOW).

Priority is NEVER delegated to an LLM. Weights are transparent and auditable:
- Safety hazards (fallen wire, sparking, smoke/fire, shock, leaning pole): +55 to +70
- Critical facilities (hospital, water works, emergency services) + Forecast overload ratio: +10 to +35
- Outage overlap / fault severity / anomaly signal: +8 to +20
- Urban / multi-premise scope: +5
"""
from __future__ import annotations

from typing import Optional

from app.schemas.agent import ComplaintExtraction, PriorityBreakdown, PriorityTier


def compute_priority(
    extraction: ComplaintExtraction,
    feeder_info: Optional[dict] = None,
    active_outages: Optional[list[dict]] = None,
    forecast_peak_kw: Optional[float] = None,
    flagged_anomalies: Optional[list[dict]] = None,
) -> PriorityBreakdown:
    rationale: list[str] = []
    safety_pts = 0.0
    critical_pts = 0.0
    outage_pts = 0.0
    scope_pts = 0.0

    # 1. Life-safety hazard scoring
    if extraction.is_life_safety_hazard:
        safety_pts += 55.0
        rationale.append(f"Life-safety hazard detected ({', '.join(extraction.safety_hazards)}): +55")
        if (
            "smoke_fire" in extraction.safety_hazards
            or "electric_shock" in extraction.safety_hazards
            or len(extraction.safety_hazards) >= 2
        ):
            safety_pts += 15.0
            rationale.append("Compounded hazard severity (fire/shock/multiple hazards): +15")

    # 2. Critical facility + Forecast feeder load ratio (aligned with SOP-05 80%/95% thresholds)
    feeder_areas = str((feeder_info or {}).get("areas", "") or "").lower()
    has_critical_area = extraction.critical_facility or any(
        kw in feeder_areas for kw in ("hospital", "water works")
    )
    if has_critical_area and extraction.fault_type not in ("billing", "service_request", "acknowledgement"):
        critical_pts += 20.0
        rationale.append("Critical facility / hospital / water works feeder impact: +20")

    rated_kw = float((feeder_info or {}).get("rated_kw") or 0.0)
    if forecast_peak_kw is not None and rated_kw > 0:
        load_ratio = float(forecast_peak_kw) / rated_kw
        if load_ratio >= 0.95:
            critical_pts += 15.0
            rationale.append(f"Forecast peak load {load_ratio:.0%} >= 95% rated capacity (SOP-05 action): +15")
        elif load_ratio >= 0.80:
            critical_pts += 10.0
            rationale.append(f"Forecast peak load {load_ratio:.0%} >= 80% rated capacity (SOP-05 alert): +10")

    # 3. Outage overlap & fault severity
    unplanned_outages = [o for o in (active_outages or []) if not bool(o.get("planned"))]
    if unplanned_outages or extraction.fault_type == "feeder_outage":
        outage_pts += 20.0
        rationale.append("Feeder-level outage / active unplanned outage overlap: +20")
    elif extraction.fault_type in ("transformer_overload", "voltage_fluctuation"):
        outage_pts += 12.0
        rationale.append(f"Equipment / voltage fault ({extraction.fault_type}): +12")
    elif extraction.fault_type in ("single_premise_outage", "meter_tamper"):
        outage_pts += 8.0
        rationale.append(f"Single-premise supply or meter issue ({extraction.fault_type}): +8")

    if flagged_anomalies and extraction.fault_type not in ("billing", "service_request", "acknowledgement"):
        outage_pts += 5.0
        rationale.append(f"Corroborated by {len(flagged_anomalies)} flagged anomaly meter(s): +5")

    # 4. Urban / broad scope modifier
    area_type = str((feeder_info or {}).get("area_type") or "").lower()
    if (
        area_type == "urban" or extraction.affected_scope in ("feeder", "street")
    ) and extraction.fault_type not in ("billing", "service_request", "acknowledgement"):
        scope_pts += 5.0
        rationale.append("Urban density or multi-customer scope: +5")

    total_score = min(100.0, round(safety_pts + critical_pts + outage_pts + scope_pts, 2))

    if extraction.is_life_safety_hazard or total_score >= 75.0:
        tier: PriorityTier = "P1_CRITICAL"
    elif total_score >= 50.0:
        tier = "P2_HIGH"
    elif total_score >= 25.0:
        tier = "P3_MEDIUM"
    else:
        tier = "P4_LOW"

    if not rationale:
        rationale.append(f"Non-urgent category ({extraction.fault_type}): baseline priority")

    return PriorityBreakdown(
        priority_tier=tier,
        priority_score=total_score,
        safety_hazard_points=safety_pts,
        critical_load_points=critical_pts,
        outage_overlap_points=outage_pts,
        scope_density_points=scope_pts,
        rationale=rationale,
    )
