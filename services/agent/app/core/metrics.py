from prometheus_client import Counter, Histogram

ERROR_COUNT = Counter(
    "gridsense_http_errors_total",
    "Total HTTP error responses",
    ["service", "status_class", "code"],
)

TRIAGE_RUNS = Counter(
    "gridsense_agent_triage_runs_total",
    "Total triage runs by outcome status and priority tier",
    ["status", "priority_tier"],
)

TRIAGE_APPROVALS = Counter(
    "gridsense_agent_approvals_total",
    "Total approval/rejection decisions processed",
    ["decision", "idempotent_replay"],
)

DEGRADED_TOOL_CALLS = Counter(
    "gridsense_agent_degraded_sources_total",
    "Total degraded downstream tool calls by source",
    ["source"],
)

PRIORITY_SCORE_HIST = Histogram(
    "gridsense_agent_priority_score",
    "Deterministic priority score distribution",
    buckets=(10.0, 25.0, 40.0, 50.0, 65.0, 75.0, 90.0, 100.0),
)
