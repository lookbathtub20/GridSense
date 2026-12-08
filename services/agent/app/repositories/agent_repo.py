"""Database repository for triage_runs, dispatch_actions, and shared GridSense tables."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Optional
import uuid

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError


class AgentRepo:
    def __init__(self, database_url: str, engine: Optional[Engine] = None) -> None:
        self.database_url = database_url
        if engine is not None:
            self.engine = engine
        else:
            connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
            self.engine = create_engine(database_url, pool_pre_ping=True, connect_args=connect_args)

    def ensure_schema(self) -> None:
        """Create agent tables (triage_runs, dispatch_actions) and fallback contract tables if missing."""
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS triage_runs (
                        run_id TEXT PRIMARY KEY,
                        status TEXT NOT NULL,
                        priority_score DOUBLE PRECISION NOT NULL,
                        priority_tier TEXT NOT NULL,
                        feeder_id TEXT,
                        fault_type TEXT,
                        escalated BOOLEAN NOT NULL DEFAULT FALSE,
                        degraded_sources_json TEXT NOT NULL,
                        extraction_json TEXT NOT NULL,
                        priority_breakdown_json TEXT NOT NULL,
                        plan_json TEXT NOT NULL,
                        steps_json TEXT NOT NULL,
                        approved_by TEXT,
                        decision_notes TEXT,
                        model_version TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS dispatch_actions (
                        action_id TEXT PRIMARY KEY,
                        run_id TEXT NOT NULL UNIQUE,
                        crew_id TEXT NOT NULL,
                        feeder_id TEXT,
                        priority_tier TEXT NOT NULL,
                        approved_by TEXT NOT NULL,
                        notes TEXT,
                        dispatched_at TEXT NOT NULL
                    )
                    """
                )
            )
            # Ensure shared contract tables exist for standalone/test environments (SQLite)
            if conn.dialect.name == "sqlite":
                conn.execute(
                    text(
                        """
                        CREATE TABLE IF NOT EXISTS feeders (
                            feeder_id TEXT PRIMARY KEY,
                            zone TEXT NOT NULL,
                            rated_kw DOUBLE PRECISION,
                            area_type TEXT,
                            areas TEXT
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        CREATE TABLE IF NOT EXISTS meters (
                            meter_id TEXT PRIMARY KEY,
                            feeder_id TEXT NOT NULL,
                            category TEXT NOT NULL,
                            sanctioned_kw DOUBLE PRECISION,
                            install_date TEXT,
                            locality TEXT
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        CREATE TABLE IF NOT EXISTS outage_events (
                            event_id TEXT PRIMARY KEY,
                            feeder_id TEXT NOT NULL,
                            start_ts TEXT NOT NULL,
                            end_ts TEXT,
                            cause TEXT,
                            planned BOOLEAN NOT NULL DEFAULT FALSE
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        CREATE TABLE IF NOT EXISTS crews (
                            crew_id TEXT PRIMARY KEY,
                            zone TEXT NOT NULL,
                            skill TEXT,
                            status TEXT,
                            base TEXT
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        CREATE TABLE IF NOT EXISTS agent_runs (
                            run_id TEXT PRIMARY KEY,
                            complaint_id TEXT,
                            status TEXT NOT NULL,
                            priority_score DOUBLE PRECISION,
                            priority_breakdown TEXT,
                            plan TEXT,
                            model_version TEXT,
                            created_at TEXT
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        CREATE TABLE IF NOT EXISTS agent_steps (
                            run_id TEXT NOT NULL,
                            step_no INTEGER NOT NULL,
                            tool TEXT NOT NULL,
                            args TEXT,
                            result TEXT,
                            ts TEXT,
                            PRIMARY KEY (run_id, step_no)
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        CREATE TABLE IF NOT EXISTS tickets (
                            ticket_id TEXT PRIMARY KEY,
                            run_id TEXT,
                            priority DOUBLE PRECISION,
                            status TEXT NOT NULL,
                            approved_by TEXT,
                            created_at TEXT
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        CREATE TABLE IF NOT EXISTS audit_log (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            actor TEXT NOT NULL,
                            action TEXT NOT NULL,
                            object TEXT,
                            ts TEXT,
                            request_id TEXT,
                            detail TEXT
                        )
                        """
                    )
                )

    def ping(self) -> None:
        with self.engine.connect() as conn:
            conn.execute(text("SELECT 1"))

    def load_feeders(self) -> list[dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text("SELECT feeder_id, zone, rated_kw, area_type, areas FROM feeders ORDER BY feeder_id")
            ).mappings().all()
            return [dict(r) for r in rows]

    def lookup_meter_feeder(self, meter_id: str) -> Optional[str]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT feeder_id FROM meters WHERE meter_id = :m"),
                {"m": meter_id},
            ).fetchone()
            return str(row[0]) if row else None

    def get_operational_context(
        self,
        feeder_id: Optional[str],
        preferred_skill: str,
    ) -> dict[str, Any]:
        """Fetch feeder details, outages, and available crews from PostgreSQL."""
        with self.engine.connect() as conn:
            feeder_info: Optional[dict] = None
            outages: list[dict] = []
            crews: list[dict] = []

            if feeder_id:
                row = conn.execute(
                    text(
                        "SELECT feeder_id, zone, rated_kw, area_type, areas FROM feeders WHERE feeder_id = :fid"
                    ),
                    {"fid": feeder_id},
                ).mappings().first()
                if row:
                    feeder_info = dict(row)

                outage_rows = conn.execute(
                    text(
                        """
                        SELECT event_id, feeder_id, start_ts, end_ts, cause, planned
                        FROM outage_events
                        WHERE feeder_id = :fid
                        ORDER BY start_ts DESC
                        LIMIT 5
                        """
                    ),
                    {"fid": feeder_id},
                ).mappings().all()
                outages = [
                    {
                        "event_id": r["event_id"],
                        "feeder_id": r["feeder_id"],
                        "start_ts": str(r["start_ts"]),
                        "end_ts": str(r["end_ts"]) if r["end_ts"] is not None else None,
                        "cause": r["cause"],
                        "planned": bool(r["planned"]),
                    }
                    for r in outage_rows
                ]

            if feeder_info and feeder_info.get("zone"):
                crew_rows = conn.execute(
                    text(
                        """
                        SELECT crew_id, zone, skill, status, base
                        FROM crews
                        WHERE status = 'available' AND zone = :zone
                        ORDER BY CASE WHEN skill = :skill THEN 0 ELSE 1 END, crew_id
                        """
                    ),
                    {"zone": feeder_info["zone"], "skill": preferred_skill},
                ).mappings().all()
                crews = [dict(r) for r in crew_rows]

            if not crews:
                crew_rows = conn.execute(
                    text(
                        """
                        SELECT crew_id, zone, skill, status, base
                        FROM crews
                        WHERE status = 'available'
                        ORDER BY CASE WHEN skill = :skill THEN 0 ELSE 1 END, crew_id
                        LIMIT 5
                        """
                    ),
                    {"skill": preferred_skill},
                ).mappings().all()
                crews = [dict(r) for r in crew_rows]

            return {
                "feeder": feeder_info,
                "outages": outages,
                "available_crews": crews,
            }

    def save_triage_run(
        self,
        run_id: str,
        status: str,
        priority_score: float,
        priority_tier: str,
        feeder_id: Optional[str],
        fault_type: str,
        escalated: bool,
        degraded_sources: list[str],
        extraction: dict[str, Any],
        priority_breakdown: dict[str, Any],
        plan: dict[str, Any],
        steps: list[dict[str, Any]],
        model_version: str,
        actor: str,
        request_id: str,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO triage_runs (
                        run_id, status, priority_score, priority_tier, feeder_id, fault_type,
                        escalated, degraded_sources_json, extraction_json,
                        priority_breakdown_json, plan_json, steps_json,
                        model_version, created_at, updated_at
                    ) VALUES (
                        :run_id, :status, :priority_score, :priority_tier, :feeder_id, :fault_type,
                        :escalated, :degraded_sources_json, :extraction_json,
                        :priority_breakdown_json, :plan_json, :steps_json,
                        :model_version, :created_at, :updated_at
                    )
                    """
                ),
                {
                    "run_id": run_id,
                    "status": status,
                    "priority_score": priority_score,
                    "priority_tier": priority_tier,
                    "feeder_id": feeder_id,
                    "fault_type": fault_type,
                    "escalated": escalated,
                    "degraded_sources_json": json.dumps(degraded_sources),
                    "extraction_json": json.dumps(extraction),
                    "priority_breakdown_json": json.dumps(priority_breakdown),
                    "plan_json": json.dumps(plan),
                    "steps_json": json.dumps(steps, default=str),
                    "model_version": model_version,
                    "created_at": now,
                    "updated_at": now,
                },
            )

            # Mirror to shared contract tables (agent_runs, agent_steps, audit_log)
            try:
                is_pg = conn.dialect.name == "postgresql"
                pb_cast = "CAST(:pb AS JSONB)" if is_pg else ":pb"
                pl_cast = "CAST(:pl AS JSONB)" if is_pg else ":pl"
                conn.execute(
                    text(
                        f"""
                        INSERT INTO agent_runs (
                            run_id, complaint_id, status, priority_score,
                            priority_breakdown, plan, model_version, created_at
                        ) VALUES (
                            :run_id, NULL, :status, :score, {pb_cast}, {pl_cast}, :mv, :ts
                        )
                        ON CONFLICT (run_id) DO NOTHING
                        """
                    ),
                    {
                        "run_id": run_id,
                        "status": "pending_approval" if status == "awaiting_approval" else status,
                        "score": priority_score,
                        "pb": json.dumps(priority_breakdown),
                        "pl": json.dumps(plan),
                        "mv": model_version,
                        "ts": now,
                    },
                )
                for st in steps:
                    args_cast = "CAST(:args AS JSONB)" if is_pg else ":args"
                    res_cast = "CAST(:res AS JSONB)" if is_pg else ":res"
                    conn.execute(
                        text(
                            f"""
                            INSERT INTO agent_steps (run_id, step_no, tool, args, result, ts)
                            VALUES (:run_id, :step_no, :tool, {args_cast}, {res_cast}, :ts)
                            ON CONFLICT (run_id, step_no) DO NOTHING
                            """
                        ),
                        {
                            "run_id": run_id,
                            "step_no": st["step_no"],
                            "tool": st["tool"],
                            "args": json.dumps(st.get("args", {})),
                            "res": json.dumps(st.get("result", {}), default=str),
                            "ts": str(st.get("ts", now)),
                        },
                    )
                det_cast = "CAST(:detail AS JSONB)" if is_pg else ":detail"
                conn.execute(
                    text(
                        f"""
                        INSERT INTO audit_log (actor, action, object, ts, request_id, detail)
                        VALUES (:actor, :action, :obj, :ts, :rid, {det_cast})
                        """
                    ),
                    {
                        "actor": actor,
                        "action": "triage_proposed",
                        "obj": run_id,
                        "ts": now,
                        "rid": request_id,
                        "detail": json.dumps(
                            {
                                "status": status,
                                "priority_tier": priority_tier,
                                "priority_score": priority_score,
                                "escalated": escalated,
                                "injection_detected": extraction.get("injection_detected", False),
                                "degraded_sources": degraded_sources,
                            }
                        ),
                    },
                )
            except SQLAlchemyError:
                # Never fail primary triage persistence if optional mirror tables differ
                pass

        return self.get_run(run_id)  # type: ignore[return-value]

    def _row_to_run(self, r: Any, dispatch_row: Any = None) -> dict[str, Any]:
        dispatch_dict = None
        if dispatch_row is not None:
            dispatch_dict = {
                "action_id": dispatch_row["action_id"],
                "run_id": dispatch_row["run_id"],
                "crew_id": dispatch_row["crew_id"],
                "feeder_id": dispatch_row["feeder_id"],
                "priority_tier": dispatch_row["priority_tier"],
                "approved_by": dispatch_row["approved_by"],
                "notes": dispatch_row["notes"],
                "dispatched_at": dispatch_row["dispatched_at"],
            }
        return {
            "run_id": r["run_id"],
            "status": r["status"],
            "priority_score": float(r["priority_score"]),
            "priority_tier": r["priority_tier"],
            "feeder_id": r["feeder_id"],
            "fault_type": r["fault_type"],
            "escalated": bool(r["escalated"]),
            "degraded_sources": json.loads(r["degraded_sources_json"]),
            "extraction": json.loads(r["extraction_json"]),
            "priority_breakdown": json.loads(r["priority_breakdown_json"]),
            "plan": json.loads(r["plan_json"]),
            "steps": json.loads(r["steps_json"]),
            "approved_by": r["approved_by"],
            "decision_notes": r["decision_notes"],
            "model_version": r["model_version"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
            "dispatch_action": dispatch_dict,
        }

    def get_run(self, run_id: str) -> Optional[dict[str, Any]]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT * FROM triage_runs WHERE run_id = :rid"),
                {"rid": run_id},
            ).mappings().first()
            if not row:
                return None
            disp = conn.execute(
                text("SELECT * FROM dispatch_actions WHERE run_id = :rid"),
                {"rid": run_id},
            ).mappings().first()
            return self._row_to_run(row, disp)

    def list_runs(self, status: Optional[str] = None) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            if status:
                rows = conn.execute(
                    text("SELECT * FROM triage_runs WHERE status = :st ORDER BY created_at DESC LIMIT 100"),
                    {"st": status},
                ).mappings().all()
            else:
                rows = conn.execute(
                    text("SELECT * FROM triage_runs ORDER BY created_at DESC LIMIT 100")
                ).mappings().all()
            dispatches = {
                d["run_id"]: d
                for d in conn.execute(text("SELECT * FROM dispatch_actions")).mappings().all()
            }
            return [self._row_to_run(r, dispatches.get(r["run_id"])) for r in rows]

    def decide_run(
        self,
        run_id: str,
        decision: str,
        actor: str,
        approved_by: str,
        notes: Optional[str],
        requested_crew_id: Optional[str],
        request_id: str,
    ) -> tuple[Optional[dict[str, Any]], bool]:
        """Idempotently approve (dispatching crew) or reject a triage run.

        Returns (run_dict, idempotent_replay).
        Raises ValueError on conflicting state transitions (e.g. approve after reject).
        """
        now = datetime.now(timezone.utc).isoformat()
        with self.engine.begin() as conn:
            row = conn.execute(
                text("SELECT * FROM triage_runs WHERE run_id = :rid"),
                {"rid": run_id},
            ).mappings().first()
            if not row:
                return None, False

            cur_status = row["status"]
            if decision == "approve":
                if cur_status == "approved":
                    disp = conn.execute(
                        text("SELECT * FROM dispatch_actions WHERE run_id = :rid"),
                        {"rid": run_id},
                    ).mappings().first()
                    return self._row_to_run(row, disp), True
                if cur_status == "rejected":
                    raise ValueError(f"Run {run_id} was already rejected and cannot be approved")

                plan = json.loads(row["plan_json"])
                crew_id = requested_crew_id or plan.get("recommended_crew_id")

                # Verify or select available crew inside transaction
                if crew_id:
                    crew_row = conn.execute(
                        text("SELECT crew_id, status FROM crews WHERE crew_id = :cid"),
                        {"cid": crew_id},
                    ).mappings().first()
                    if crew_row and crew_row["status"] != "available":
                        if requested_crew_id:
                            raise ValueError(
                                f"Requested crew {crew_id} is not available (status={crew_row['status']})"
                            )
                        crew_id = None

                if not crew_id:
                    alt = conn.execute(
                        text("SELECT crew_id FROM crews WHERE status = 'available' ORDER BY crew_id LIMIT 1")
                    ).fetchone()
                    crew_id = str(alt[0]) if alt else "CREW-UNASSIGNED"

                if crew_id != "CREW-UNASSIGNED":
                    conn.execute(
                        text("UPDATE crews SET status = 'dispatched' WHERE crew_id = :cid"),
                        {"cid": crew_id},
                    )

                action_id = f"DSP-{uuid.uuid4().hex[:8].upper()}"
                conn.execute(
                    text(
                        """
                        INSERT INTO dispatch_actions (
                            action_id, run_id, crew_id, feeder_id, priority_tier,
                            approved_by, notes, dispatched_at
                        ) VALUES (
                            :action_id, :run_id, :crew_id, :feeder_id, :priority_tier,
                            :approved_by, :notes, :dispatched_at
                        )
                        ON CONFLICT (run_id) DO NOTHING
                        """
                    ),
                    {
                        "action_id": action_id,
                        "run_id": run_id,
                        "crew_id": crew_id,
                        "feeder_id": row["feeder_id"],
                        "priority_tier": row["priority_tier"],
                        "approved_by": approved_by,
                        "notes": notes,
                        "dispatched_at": now,
                    },
                )
                conn.execute(
                    text(
                        """
                        UPDATE triage_runs
                        SET status = 'approved', approved_by = :ab, decision_notes = :notes, updated_at = :now
                        WHERE run_id = :rid
                        """
                    ),
                    {"ab": approved_by, "notes": notes, "now": now, "rid": run_id},
                )

                try:
                    is_pg = conn.dialect.name == "postgresql"
                    det_cast = "CAST(:detail AS JSONB)" if is_pg else ":detail"
                    conn.execute(
                        text("UPDATE agent_runs SET status = 'approved' WHERE run_id = :rid"),
                        {"rid": run_id},
                    )
                    conn.execute(
                        text(
                            """
                            INSERT INTO tickets (ticket_id, run_id, priority, status, approved_by, created_at)
                            VALUES (:tid, :rid, :prio, 'open', :ab, :now)
                            ON CONFLICT (ticket_id) DO NOTHING
                            """
                        ),
                        {
                            "tid": f"TKT-{run_id[-6:]}",
                            "rid": run_id,
                            "prio": float(row["priority_score"]),
                            "ab": approved_by,
                            "now": now,
                        },
                    )
                    conn.execute(
                        text(
                            f"""
                            INSERT INTO audit_log (actor, action, object, ts, request_id, detail)
                            VALUES (:actor, 'crew_dispatched', :obj, :ts, :rid, {det_cast})
                            """
                        ),
                        {
                            "actor": actor,
                            "obj": run_id,
                            "ts": now,
                            "rid": request_id,
                            "detail": json.dumps(
                                {"crew_id": crew_id, "approved_by": approved_by, "action_id": action_id}
                            ),
                        },
                    )
                except SQLAlchemyError:
                    pass

                updated_row = conn.execute(
                    text("SELECT * FROM triage_runs WHERE run_id = :rid"), {"rid": run_id}
                ).mappings().first()
                disp_row = conn.execute(
                    text("SELECT * FROM dispatch_actions WHERE run_id = :rid"), {"rid": run_id}
                ).mappings().first()
                return self._row_to_run(updated_row, disp_row), False

            # decision == "reject"
            if cur_status == "rejected":
                return self._row_to_run(row, None), True
            if cur_status == "approved":
                raise ValueError(f"Run {run_id} was already approved and dispatched")

            conn.execute(
                text(
                    """
                    UPDATE triage_runs
                    SET status = 'rejected', approved_by = :ab, decision_notes = :notes, updated_at = :now
                    WHERE run_id = :rid
                    """
                ),
                {"ab": approved_by, "notes": notes, "now": now, "rid": run_id},
            )
            try:
                is_pg = conn.dialect.name == "postgresql"
                det_cast = "CAST(:detail AS JSONB)" if is_pg else ":detail"
                conn.execute(
                    text("UPDATE agent_runs SET status = 'rejected' WHERE run_id = :rid"),
                    {"rid": run_id},
                )
                conn.execute(
                    text(
                        f"""
                        INSERT INTO audit_log (actor, action, object, ts, request_id, detail)
                        VALUES (:actor, 'triage_rejected', :obj, :ts, :rid, {det_cast})
                        """
                    ),
                    {
                        "actor": actor,
                        "obj": run_id,
                        "ts": now,
                        "rid": request_id,
                        "detail": json.dumps({"rejected_by": approved_by, "notes": notes}),
                    },
                )
            except SQLAlchemyError:
                pass

            updated_row = conn.execute(
                text("SELECT * FROM triage_runs WHERE run_id = :rid"), {"rid": run_id}
            ).mappings().first()
            return self._row_to_run(updated_row, None), False

    def briefing_summary(self, zone: Optional[str] = None) -> dict[str, Any]:
        with self.engine.connect() as conn:
            if zone:
                avail_crews = conn.execute(
                    text("SELECT COUNT(*) FROM crews WHERE status = 'available' AND zone = :z"),
                    {"z": zone},
                ).scalar() or 0
                feeders = conn.execute(
                    text("SELECT COUNT(*) FROM feeders WHERE zone = :z"), {"z": zone}
                ).scalar() or 0
            else:
                avail_crews = conn.execute(
                    text("SELECT COUNT(*) FROM crews WHERE status = 'available'")
                ).scalar() or 0
                feeders = conn.execute(text("SELECT COUNT(*) FROM feeders")).scalar() or 0

            awaiting = conn.execute(
                text("SELECT COUNT(*) FROM triage_runs WHERE status IN ('awaiting_approval', 'escalated')")
            ).scalar() or 0
            dispatched = conn.execute(
                text("SELECT COUNT(*) FROM dispatch_actions")
            ).scalar() or 0

            return {
                "feeders_count": int(feeders),
                "available_crews": int(avail_crews),
                "pending_triage_runs": int(awaiting),
                "dispatched_actions": int(dispatched),
            }
