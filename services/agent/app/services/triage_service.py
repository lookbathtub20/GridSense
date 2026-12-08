"""Controlled 5-step Operations Triage Agent workflow."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
import uuid

from sqlalchemy.exc import SQLAlchemyError

from app.clients.peer_clients import PeerServiceClients
from app.core.config import settings
from app.core.metrics import DEGRADED_TOOL_CALLS, PRIORITY_SCORE_HIST, TRIAGE_APPROVALS, TRIAGE_RUNS
from app.repositories.agent_repo import AgentRepo
from app.schemas.agent import ComplaintIn
from app.services.extractor import extract_complaint_structured
from app.services.priority import compute_priority


def _preferred_skill_for_fault(fault_type: str) -> str:
    if fault_type == "transformer_overload":
        return "transformer"
    if fault_type == "meter_tamper":
        return "meter"
    return "line"


def _sop_question_for_extraction(fault_type: str, hazards: list[str]) -> str:
    if hazards or fault_type == "safety_hazard":
        return "What are the immediate steps, distance, crew arrival target, and re-energisation rules for a safety hazard or fallen conductor?"
    if fault_type == "transformer_overload":
        return "What are the transformer overload alert and action thresholds and load shedding rules?"
    if fault_type == "feeder_outage":
        return "What is the feeder trip response procedure and manual re-energisation rule?"
    if fault_type == "meter_tamper":
        return "What is the procedure and outcome code for meter inspection and suspected tampering?"
    return "How are outage complaints classified, acknowledged, and prioritised?"


class TriageService:
    def __init__(self, repo: AgentRepo, clients: PeerServiceClients) -> None:
        self.repo = repo
        self.clients = clients

    def run_triage(
        self,
        complaint: ComplaintIn,
        actor: str,
        bearer_token: Optional[str],
        request_id: str,
    ) -> dict[str, Any]:
        run_id = f"RUN-{uuid.uuid4().hex[:10].upper()}"
        steps: list[dict[str, Any]] = []
        degraded_sources: list[str] = []

        def _now_iso() -> str:
            return datetime.now(timezone.utc).isoformat()

        # Pre-fetch feeder catalog (degrades gracefully if DB unavailable)
        feeders: list[dict] = []
        meter_feeder_id: Optional[str] = None
        try:
            feeders = self.repo.load_feeders()
            if complaint.consumer_ref:
                meter_feeder_id = self.repo.lookup_meter_feeder(complaint.consumer_ref.strip().upper())
        except SQLAlchemyError:
            if "postgres" not in degraded_sources:
                degraded_sources.append("postgres")
                DEGRADED_TOOL_CALLS.labels(source="postgres").inc()

        # ------------------------------------------------------------------
        # Step 1: Structured Pydantic extraction (prompt-injection hardened)
        # ------------------------------------------------------------------
        extraction = extract_complaint_structured(
            complaint=complaint,
            feeders=feeders,
            meter_feeder_id=meter_feeder_id,
        )
        steps.append(
            {
                "step_no": 1,
                "tool": "structured_extractor",
                "args": {"channel": complaint.channel, "has_consumer_ref": bool(complaint.consumer_ref)},
                "result": extraction.model_dump(),
                "ts": _now_iso(),
            }
        )

        # ------------------------------------------------------------------
        # Step 2: Bounded tool-calling loop with strict timeouts & fallback
        # ------------------------------------------------------------------
        preferred_skill = _preferred_skill_for_fault(extraction.fault_type)
        tool_budget = settings.max_tool_calls
        calls_used = 0

        feeder_info: Optional[dict] = None
        outages: list[dict] = []
        available_crews: list[dict] = []
        forecast_peak_kw: Optional[float] = None
        anomalies: list[dict] = []
        sop_citations: list[dict] = []
        sop_answer: Optional[str] = None

        allowlisted_tools = ["postgres_context", "forecast_api", "anomaly_api", "knowledge_api"]
        for tool_name in allowlisted_tools:
            if calls_used >= tool_budget:
                break
            calls_used += 1
            step_no = len(steps) + 1

            if tool_name == "postgres_context":
                try:
                    ctx = self.repo.get_operational_context(
                        feeder_id=extraction.feeder_id,
                        preferred_skill=preferred_skill,
                    )
                    feeder_info = ctx["feeder"]
                    outages = ctx["outages"]
                    available_crews = ctx["available_crews"]
                    result_payload = {
                        "ok": True,
                        "feeder_found": feeder_info is not None,
                        "outage_count": len(outages),
                        "available_crew_count": len(available_crews),
                    }
                except SQLAlchemyError as exc:
                    if "postgres" not in degraded_sources:
                        degraded_sources.append("postgres")
                        DEGRADED_TOOL_CALLS.labels(source="postgres").inc()
                    result_payload = {"ok": False, "degraded": True, "error": type(exc).__name__}

                steps.append(
                    {
                        "step_no": step_no,
                        "tool": "postgres_context",
                        "args": {"feeder_id": extraction.feeder_id, "preferred_skill": preferred_skill},
                        "result": result_payload,
                        "ts": _now_iso(),
                    }
                )

            elif tool_name == "forecast_api":
                if not extraction.feeder_id:
                    steps.append(
                        {
                            "step_no": step_no,
                            "tool": "forecast_api",
                            "args": {"feeder_id": None},
                            "result": {"skipped": True, "reason": "No feeder_id resolved"},
                            "ts": _now_iso(),
                        }
                    )
                    continue
                res = self.clients.get_forecast(
                    feeder_id=extraction.feeder_id,
                    horizon=6,
                    token=bearer_token,
                    request_id=request_id,
                )
                if res.ok:
                    forecast_peak_kw = res.data.get("peak_kw")
                    result_payload = {"ok": True, **res.data}
                else:
                    degraded_sources.append("forecast")
                    DEGRADED_TOOL_CALLS.labels(source="forecast").inc()
                    result_payload = {"ok": False, "degraded": True, "error": res.error}
                steps.append(
                    {
                        "step_no": step_no,
                        "tool": "forecast_api",
                        "args": {"feeder_id": extraction.feeder_id, "horizon": 6},
                        "result": result_payload,
                        "ts": _now_iso(),
                    }
                )

            elif tool_name == "anomaly_api":
                res = self.clients.get_anomalies(
                    feeder_id=extraction.feeder_id,
                    top_k=5,
                    token=bearer_token,
                    request_id=request_id,
                )
                if res.ok:
                    anomalies = res.data.get("items", [])
                    result_payload = {"ok": True, "count": len(anomalies)}
                else:
                    degraded_sources.append("anomaly")
                    DEGRADED_TOOL_CALLS.labels(source="anomaly").inc()
                    result_payload = {"ok": False, "degraded": True, "error": res.error}
                steps.append(
                    {
                        "step_no": step_no,
                        "tool": "anomaly_api",
                        "args": {"feeder_id": extraction.feeder_id, "top_k": 5},
                        "result": result_payload,
                        "ts": _now_iso(),
                    }
                )

            elif tool_name == "knowledge_api":
                sop_q = _sop_question_for_extraction(extraction.fault_type, extraction.safety_hazards)
                res = self.clients.ask_knowledge(
                    question=sop_q,
                    token=bearer_token,
                    request_id=request_id,
                )
                if res.ok:
                    sop_answer = res.data.get("answer")
                    sop_citations = res.data.get("citations", [])
                    result_payload = {
                        "ok": True,
                        "refused": res.data.get("refused", False),
                        "citations_count": len(sop_citations),
                    }
                else:
                    degraded_sources.append("knowledge")
                    DEGRADED_TOOL_CALLS.labels(source="knowledge").inc()
                    result_payload = {"ok": False, "degraded": True, "error": res.error}
                steps.append(
                    {
                        "step_no": step_no,
                        "tool": "knowledge_api",
                        "args": {"question": sop_q},
                        "result": result_payload,
                        "ts": _now_iso(),
                    }
                )

        # ------------------------------------------------------------------
        # Step 3: Deterministic priority scoring in pure Python
        # ------------------------------------------------------------------
        priority = compute_priority(
            extraction=extraction,
            feeder_info=feeder_info,
            active_outages=outages,
            forecast_peak_kw=forecast_peak_kw,
            flagged_anomalies=anomalies,
        )
        PRIORITY_SCORE_HIST.observe(priority.priority_score)
        steps.append(
            {
                "step_no": len(steps) + 1,
                "tool": "deterministic_priority_scorer",
                "args": {"feeder_id": extraction.feeder_id, "fault_type": extraction.fault_type},
                "result": priority.model_dump(),
                "ts": _now_iso(),
            }
        )

        # ------------------------------------------------------------------
        # Step 4: Mandatory Human Approval Gate (or immediate escalation)
        # ------------------------------------------------------------------
        recommended_crew = available_crews[0] if available_crews else None
        escalated = bool(extraction.is_life_safety_hazard)
        run_status = "escalated" if escalated else "awaiting_approval"

        actions: list[str] = []
        if escalated:
            actions.append(
                "IMMEDIATE ESCALATION: Treat conductor as live, instruct caller to keep >= 10m clear, escalate to human supervisor, and dispatch crew within 15 minutes (SOP-03)."
            )
        if recommended_crew:
            actions.append(
                f"Propose dispatching crew {recommended_crew['crew_id']} ({recommended_crew.get('skill')}, {recommended_crew.get('base')}) pending human approval."
            )
        else:
            actions.append("No available crew in local DB; hold for dispatcher crew assignment upon approval.")

        plan = {
            "summary": extraction.sanitized_summary,
            "feeder_id": extraction.feeder_id,
            "fault_type": extraction.fault_type,
            "priority_tier": priority.priority_tier,
            "priority_score": priority.priority_score,
            "escalated": escalated,
            "escalation_reason": (
                f"Life-safety hazard(s): {', '.join(extraction.safety_hazards)}" if escalated else None
            ),
            "requires_human_approval": True,
            "recommended_crew_id": recommended_crew["crew_id"] if recommended_crew else None,
            "recommended_crew": recommended_crew,
            "proposed_actions": actions,
            "sop_guidance": sop_answer,
            "sop_citations": sop_citations,
            "degraded_sources": degraded_sources,
            "forecast_peak_kw": forecast_peak_kw,
            "flagged_anomalies_count": len(anomalies),
        }

        steps.append(
            {
                "step_no": len(steps) + 1,
                "tool": "human_approval_gate",
                "args": {"escalated": escalated},
                "result": {"status": run_status, "recommended_crew_id": plan["recommended_crew_id"]},
                "ts": _now_iso(),
            }
        )

        TRIAGE_RUNS.labels(status=run_status, priority_tier=priority.priority_tier).inc()

        return self.repo.save_triage_run(
            run_id=run_id,
            status=run_status,
            priority_score=priority.priority_score,
            priority_tier=priority.priority_tier,
            feeder_id=extraction.feeder_id,
            fault_type=extraction.fault_type,
            escalated=escalated,
            degraded_sources=degraded_sources,
            extraction=extraction.model_dump(),
            priority_breakdown=priority.model_dump(),
            plan=plan,
            steps=steps,
            model_version=settings.model_version,
            actor=actor,
            request_id=request_id,
        )

    # ------------------------------------------------------------------
    # Step 5: Idempotent approval & crew dispatch
    # ------------------------------------------------------------------
    def decide_triage(
        self,
        run_id: str,
        decision: str,
        actor: str,
        approved_by: Optional[str],
        notes: Optional[str],
        crew_id: Optional[str],
        request_id: str,
    ) -> Optional[dict[str, Any]]:
        run, replay = self.repo.decide_run(
            run_id=run_id,
            decision=decision,
            actor=actor,
            approved_by=approved_by or actor,
            notes=notes,
            requested_crew_id=crew_id,
            request_id=request_id,
        )
        if run is not None:
            TRIAGE_APPROVALS.labels(
                decision=decision,
                idempotent_replay="true" if replay else "false",
            ).inc()
        return run

    def build_briefing(
        self,
        zone: Optional[str],
        bearer_token: Optional[str],
        request_id: str,
    ) -> dict[str, Any]:
        sources = ["postgres"]
        summary = self.repo.briefing_summary(zone=zone)
        sop_res = self.clients.ask_knowledge(
            question="What are the service restoration standards and complaint acknowledgement targets?",
            token=bearer_token,
            request_id=request_id,
        )
        if sop_res.ok:
            sources.append("knowledge")
        text_parts = [
            f"GridSense Shift Briefing{f' ({zone})' if zone else ''}: "
            f"{summary['feeders_count']} feeders monitored, "
            f"{summary['available_crews']} crews available, "
            f"{summary['pending_triage_runs']} triage runs awaiting human decision, "
            f"{summary['dispatched_actions']} dispatches executed."
        ]
        if sop_res.ok and not sop_res.data.get("refused"):
            text_parts.append(f"SOP reminder: {sop_res.data.get('answer', '')}")
        return {"text": " ".join(text_parts), "sources": sources}
