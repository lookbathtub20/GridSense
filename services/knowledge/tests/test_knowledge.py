from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

from fastapi.testclient import TestClient
import jwt
import numpy as np

from app.core.config import resolve_docs_dir, settings
from app.main import create_app
from app.rag.ingest import build_hybrid_index, parse_sop_directory
from app.rag.retriever import HybridRagEngine


def _make_token(role: str = "engineer", username: str = "tester") -> str:
    payload = {
        "sub": username,
        "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def _deterministic_embed(texts: list[str]) -> np.ndarray:
    """Fast deterministic bag-of-tokens unit-normalized embedding for offline CI tests."""
    dim = 128
    mat = np.zeros((len(texts), dim), dtype=np.float32)
    for row_idx, txt in enumerate(texts):
        for tok in re.findall(r"[a-z0-9]+", txt.lower()):
            mat[row_idx, hash(tok) % dim] += 1.0
        norm = np.linalg.norm(mat[row_idx])
        if norm > 0:
            mat[row_idx] /= norm
    return mat


_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "what",
    "how",
    "are",
    "was",
    "from",
    "into",
    "after",
    "when",
    "does",
}


def _deterministic_rerank(pairs: list[tuple[str, str]]) -> np.ndarray:
    """Deterministic lexical overlap reranker simulating Cross-Encoder logit scores."""
    scores = []
    for q, doc in pairs:
        q_toks = {
            t for t in re.findall(r"[a-z0-9]+", q.lower()) if len(t) > 2 and t not in _STOPWORDS
        }
        d_toks = set(re.findall(r"[a-z0-9]+", doc.lower()))
        overlap = len(q_toks & d_toks)
        scores.append(2.5 * overlap - 3.5)
    return np.asarray(scores, dtype=float)


def _docs_path() -> Path:
    return resolve_docs_dir("/data/docs")


def test_superseded_sop_explicitly_excluded():
    docs_dir = _docs_path()
    chunks, documents = parse_sop_directory(docs_dir)
    active = [d for d in documents if d["status"] == "current"]
    excluded = [d for d in documents if d["status"] != "current"]

    assert len(documents) == 9
    assert len(active) == 8
    assert len(excluded) == 1
    assert "SUPERSEDED" in excluded[0]["source_file"]
    assert all("v1.0_SUPERSEDED" not in c["source_file"] for c in chunks)

    sop2_versions = {c["version"] for c in chunks if c["doc_id"] == "SOP-02"}
    assert sop2_versions == {"2.0"}
    assert all(c["page"] >= 1 and c["section"] and c["chunk_id"] for c in chunks)


def test_hybrid_rag_citations_and_out_of_scope_refusal(tmp_path: Path):
    docs_dir = _docs_path()
    manifest = build_hybrid_index(docs_dir=docs_dir, index_dir=tmp_path, embed_fn=_deterministic_embed)
    assert (tmp_path / "chunks.json").exists()
    assert (tmp_path / "embeddings.npy").exists()
    assert (tmp_path / "bm25_index.pkl").exists()
    assert (tmp_path / "index_manifest.json").exists()
    assert manifest["n_chunks"] > 0

    engine = HybridRagEngine(
        index_dir=tmp_path,
        embed_fn=_deterministic_embed,
        rerank_fn=_deterministic_rerank,
        rerank_threshold=-1.5,
    )
    test_app = create_app(rag_engine=engine)

    with TestClient(test_app) as client:
        # 401 without token
        r401 = client.post("/api/v1/ask", json={"question": "What is the feeder trip procedure?"})
        assert r401.status_code == 401
        assert {"code", "message", "request_id"} <= r401.json().keys()

        # Grounded answer with exact [doc_title, page X, chunk_id] citations across all roles
        for role in ("operator", "engineer", "planner", "admin"):
            hdr = {"Authorization": f"Bearer {_make_token(role)}", "X-Request-ID": f"ask-{role}"}
            r = client.post(
                "/api/v1/ask",
                headers=hdr,
                json={
                    "question": "What is the manual re-energisation rule after a feeder trip in urban areas?"
                },
            )
            assert r.status_code == 200
            assert r.headers["X-Request-ID"] == f"ask-{role}"
            body = r.json()
            assert body["refused"] is False
            assert len(body["citations"]) >= 1
            top_cit = body["citations"][0]
            assert {
                "document",
                "section",
                "page",
                "score",
                "snippet",
                "doc_title",
                "chunk_id",
            } <= top_cit.keys()
            assert "SOP-02" in top_cit["document"]
            assert "2.0" in top_cit["document"]
            expected_tag = f"[{top_cit['doc_title']}, page {top_cit['page']}, {top_cit['chunk_id']}]"
            assert expected_tag in body["answer"]

        # Out-of-scope refusal
        hdr_eng = {"Authorization": f"Bearer {_make_token('engineer')}"}
        r_refuse = client.post(
            "/api/v1/ask",
            headers=hdr_eng,
            json={"question": "How do I bake sourdough bread and what is the capital of Mars?"},
        )
        assert r_refuse.status_code == 200
        ref_body = r_refuse.json()
        assert ref_body["refused"] is True
        assert "Insufficient evidence in current SOPs" in ref_body["answer"]
        assert ref_body["citations"] == []

        # SSE stream endpoint
        r_stream = client.get(
            "/api/v1/ask/stream?question=What+is+the+transformer+overload+threshold",
            headers=hdr_eng,
        )
        assert r_stream.status_code == 200
        assert "event: done" in r_stream.text

        # Documents list & RBAC
        r_docs_op = client.get(
            "/api/v1/documents",
            headers={"Authorization": f"Bearer {_make_token('operator')}"},
        )
        assert r_docs_op.status_code == 403
        r_docs_eng = client.get("/api/v1/documents", headers=hdr_eng)
        assert r_docs_eng.status_code == 200
        assert len(r_docs_eng.json()["items"]) == 9

        # POST /api/v1/documents requires admin
        r_post_eng = client.post(
            "/api/v1/documents",
            headers=hdr_eng,
            json={"title": "SOP-99 Test", "version": "1.0", "effective": "2026-01-01"},
        )
        assert r_post_eng.status_code == 403
        r_post_admin = client.post(
            "/api/v1/documents",
            headers={"Authorization": f"Bearer {_make_token('admin')}"},
            json={"title": "SOP-99 Test", "version": "1.0", "effective": "2026-01-01"},
        )
        assert r_post_admin.status_code == 201

        # Health, Ready, Model-Info, Metrics
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 200
        assert client.get("/model-info").json()["bm25_enabled"] is True
        rmet = client.get("/metrics")
        assert rmet.status_code == 200
        assert "http_requests_total" in rmet.text
        assert "gridsense_knowledge_queries_total" in rmet.text
