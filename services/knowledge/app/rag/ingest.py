"""Hybrid RAG PDF ingestion (`python -m app.rag.ingest`).

Parses SOP PDFs, explicitly excludes superseded/obsolete versions, chunks by section/page,
and builds a Hybrid Dense (sentence-transformers) + Sparse BM25 (rank_bm25) index.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import pickle
import re
from typing import Callable

import numpy as np
from pypdf import PdfReader
from rank_bm25 import BM25Okapi

from app.core.config import resolve_docs_dir, settings

_HEADER_DOC_RE = re.compile(
    r"Document\s+([A-Z]+-\d+)\s*\|\s*Version\s+([0-9.]+)\s*\|\s*Effective\s+([0-9-]+)\s*\|\s*Status:\s*(.+)",
    re.IGNORECASE,
)
_SECTION_HEADING_RE = re.compile(r"^(\d+\.\s+[A-Za-z][^\n]{1,80})$")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """Lowercase alphanumeric tokenizer used consistently for BM25 indexing and querying."""
    return _TOKEN_RE.findall(text.lower())


def _parse_version_tuple(ver: str) -> tuple[int, ...]:
    parts: list[int] = []
    for tok in str(ver).split("."):
        try:
            parts.append(int(tok))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def extract_doc_metadata(pdf_path: Path, first_page_text: str) -> dict:
    """Extract SOP metadata and detect superseded/obsolete documents."""
    stem = pdf_path.stem
    m = _HEADER_DOC_RE.search(first_page_text)
    if m:
        doc_id = m.group(1).upper()
        version = m.group(2).strip()
        effective = m.group(3).strip()
        status_raw = m.group(4).strip()
    else:
        id_m = re.match(r"([A-Z]+-\d+)", stem, re.IGNORECASE)
        doc_id = id_m.group(1).upper() if id_m else stem
        ver_m = re.search(r"_v([0-9.]+)", stem, re.IGNORECASE)
        version = ver_m.group(1) if ver_m else "1.0"
        effective = "unknown"
        status_raw = (
            "SUPERSEDED"
            if any(k in stem.upper() for k in ("SUPERSEDED", "OBSOLETE", "WITHDRAWN", "RETIRED"))
            else "Current"
        )

    is_superseded = any(
        kw in (pdf_path.name.upper() + " " + status_raw.upper())
        for kw in ("SUPERSEDED", "OBSOLETE", "WITHDRAWN", "RETIRED")
    )
    status = "superseded" if is_superseded else "current"

    lines = [ln.strip() for ln in first_page_text.splitlines() if ln.strip()]
    doc_title = " ".join(stem.replace("_", " ").split())
    if lines and "|" in lines[0]:
        segs = [" ".join(s.strip().split()) for s in lines[0].split("|")]
        if len(segs) >= 2 and segs[1]:
            doc_title = segs[1]

    return {
        "doc_id": doc_id,
        "doc_title": doc_title,
        "version": version,
        "effective": effective,
        "status": status,
        "source_file": pdf_path.name,
    }


def chunk_page_by_sections(page_text: str, page_num: int, meta: dict) -> list[dict]:
    """Split a PDF page into section-aware chunks with exact page, section, and chunk_id metadata."""
    lines = [ln.strip() for ln in page_text.splitlines() if ln.strip()]
    body_lines = [
        ln
        for ln in lines
        if not ln.startswith("GridSense Distribution Co.")
        and not ln.startswith("Fictional training document.")
        and ln != f"Page {page_num}"
        and not _HEADER_DOC_RE.search(ln)
    ]
    if body_lines and body_lines[0].lower() in meta["doc_title"].lower():
        body_lines = body_lines[1:]

    sections: list[tuple[str, list[str]]] = []
    cur_section = "Overview"
    cur_buf: list[str] = []

    for ln in body_lines:
        if _SECTION_HEADING_RE.match(ln):
            if cur_buf:
                sections.append((cur_section, cur_buf))
            cur_section = ln
            cur_buf = []
        else:
            cur_buf.append(ln)
    if cur_buf:
        sections.append((cur_section, cur_buf))

    chunks: list[dict] = []
    for sec_idx, (section, sec_lines) in enumerate(sections, 1):
        sec_text = " ".join(sec_lines).strip()
        if not sec_text:
            continue
        sec_num = section.split(".")[0].strip() if "." in section else str(sec_idx)
        chunk_id = f"{meta['doc_id']}-v{meta['version']}-p{page_num}-s{sec_num}"
        full_text = f"{section}: {sec_text}"
        chunks.append(
            {
                "chunk_id": chunk_id,
                "doc_id": meta["doc_id"],
                "doc_title": meta["doc_title"],
                "document": f"{meta['doc_title']} (v{meta['version']})",
                "version": meta["version"],
                "effective": meta["effective"],
                "section": section,
                "page": page_num,
                "source_file": meta["source_file"],
                "text": full_text,
                "snippet": sec_text[:280],
                "tokens": tokenize(f"{meta['doc_title']} {full_text}"),
            }
        )
    return chunks


def parse_sop_directory(docs_dir: Path) -> tuple[list[dict], list[dict]]:
    """Parse all PDFs in docs_dir, explicitly excluding superseded/obsolete SOPs."""
    pdf_files = sorted(docs_dir.glob("*.pdf"))
    if not pdf_files:
        raise FileNotFoundError(f"No PDF documents found in {docs_dir}")

    parsed_docs: list[tuple[dict, list[dict]]] = []
    all_doc_records: list[dict] = []

    for pdf_path in pdf_files:
        reader = PdfReader(str(pdf_path))
        pages_text = [page.extract_text() or "" for page in reader.pages]
        first_text = pages_text[0] if pages_text else ""
        meta = extract_doc_metadata(pdf_path, first_text)

        if meta["status"] != "current":
            all_doc_records.append(meta)
            continue

        doc_chunks: list[dict] = []
        for page_num, ptext in enumerate(pages_text, 1):
            doc_chunks.extend(chunk_page_by_sections(ptext, page_num, meta))
        parsed_docs.append((meta, doc_chunks))

    # Deduplicate by doc_id keeping only the latest version if multiple current files share an ID
    latest_by_id: dict[str, tuple[dict, list[dict]]] = {}
    for meta, doc_chunks in parsed_docs:
        did = meta["doc_id"]
        if did not in latest_by_id:
            latest_by_id[did] = (meta, doc_chunks)
        else:
            prev_meta, _ = latest_by_id[did]
            if _parse_version_tuple(meta["version"]) > _parse_version_tuple(prev_meta["version"]):
                prev_meta["status"] = "superseded"
                all_doc_records.append(prev_meta)
                latest_by_id[did] = (meta, doc_chunks)
            else:
                meta["status"] = "superseded"
                all_doc_records.append(meta)

    active_chunks: list[dict] = []
    for meta, doc_chunks in latest_by_id.values():
        all_doc_records.append(meta)
        active_chunks.extend(doc_chunks)

    all_doc_records.sort(key=lambda d: (d["doc_id"], d["version"]))
    return active_chunks, all_doc_records


def build_hybrid_index(
    docs_dir: Path | None = None,
    index_dir: Path | None = None,
    embed_fn: Callable[[list[str]], np.ndarray] | None = None,
) -> dict:
    """Build and persist Hybrid Dense (embeddings) + Sparse BM25 index artifacts."""
    docs_path = docs_dir or resolve_docs_dir(settings.docs_dir)
    out_dir = Path(index_dir or settings.index_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    chunks, documents = parse_sop_directory(docs_path)
    if not chunks:
        raise RuntimeError(f"Zero active chunks extracted from {docs_path}")

    texts = [f"{c['doc_title']} | {c['text']}" for c in chunks]
    if embed_fn is None:
        from sentence_transformers import SentenceTransformer

        model = SentenceTransformer(settings.embedding_model)
        embeddings = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        embeddings = np.asarray(embeddings, dtype=np.float32)
    else:
        embeddings = np.asarray(embed_fn(texts), dtype=np.float32)

    bm25_corpus = [c["tokens"] for c in chunks]
    bm25 = BM25Okapi(bm25_corpus)

    (out_dir / "chunks.json").write_text(json.dumps(chunks, indent=2), encoding="utf-8")
    np.save(out_dir / "embeddings.npy", embeddings)
    with (out_dir / "bm25_index.pkl").open("wb") as fh:
        pickle.dump(bm25, fh)

    manifest = {
        "index_version": settings.index_version,
        "embedding_model": settings.embedding_model,
        "reranker_model": settings.reranker_model,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "docs_dir": str(docs_path),
        "n_chunks": len(chunks),
        "active_documents": [d for d in documents if d["status"] == "current"],
        "excluded_documents": [d for d in documents if d["status"] != "current"],
        "documents": documents,
    }
    (out_dir / "index_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(
        f"Built Hybrid RAG index in {out_dir}: "
        f"{len(manifest['active_documents'])} active docs, "
        f"{len(manifest['excluded_documents'])} excluded (superseded), "
        f"{len(chunks)} chunks."
    )
    return manifest


def main() -> None:
    ap = argparse.ArgumentParser(description="Build GridSense Knowledge Hybrid RAG Index")
    ap.add_argument("--docs-dir", type=Path, default=None)
    ap.add_argument("--index-dir", type=Path, default=None)
    args = ap.parse_args()
    build_hybrid_index(docs_dir=args.docs_dir, index_dir=args.index_dir)


if __name__ == "__main__":
    main()
