from prometheus_client import Counter, Gauge, Histogram

ERROR_COUNT = Counter(
    "gridsense_http_errors_total",
    "Total HTTP error responses",
    ["service", "status_class", "code"],
)

INDEX_CHUNKS = Gauge(
    "gridsense_knowledge_index_chunks",
    "Number of indexed chunks in the active Knowledge RAG index",
    ["index_version"],
)

KNOWLEDGE_QUERIES = Counter(
    "gridsense_knowledge_queries_total",
    "Total Knowledge RAG queries by refusal outcome",
    ["refused"],
)

RERANK_SCORE_HIST = Histogram(
    "gridsense_knowledge_rerank_score",
    "Top Cross-Encoder reranker score distribution",
    buckets=(-10.0, -5.0, -2.0, -1.0, 0.0, 1.0, 2.0, 4.0, 6.0, 8.0),
)
