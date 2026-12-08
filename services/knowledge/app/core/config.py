from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    service_name: str = "knowledge"
    service_version: str = "1.0.0"
    jwt_secret: str = "dev_super_secret_key_change_in_prod_32chars"
    jwt_algorithm: str = "HS256"
    docs_dir: str = "/data/docs"
    index_dir: str = "/app/index"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    rerank_threshold: float = -1.5
    rrf_k: int = 60
    top_k_dense: int = 12
    top_k_bm25: int = 12
    top_k_rerank: int = 8
    top_k_citations: int = 3
    llm_api_key: str = ""
    index_version: str = "hybrid-rag-v1"


def resolve_docs_dir(configured: str) -> Path:
    """Resolve the SOP documents directory across container and local repo layouts."""
    p = Path(configured)
    if p.exists() and any(p.glob("*.pdf")):
        return p
    repo_root = Path(__file__).resolve().parents[4]
    for candidate in (
        repo_root / "data" / "docs",
        repo_root / "data" / "raw" / "documents",
        Path("/data/docs"),
        Path("/data/raw/documents"),
    ):
        if candidate.exists() and any(candidate.glob("*.pdf")):
            return candidate
    return p


settings = Settings()
