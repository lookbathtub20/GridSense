import json
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.core.security import require_role
from app.schemas.knowledge import AnswerOut, DocIn, DocListOut, DocOut, QuestionIn

router = APIRouter(tags=["knowledge"])


def _get_engine(request: Request):
    eng = getattr(request.app.state, "rag_engine", None)
    if eng is None:
        raise HTTPException(status_code=503, detail="Knowledge RAG index is not ready")
    return eng


@router.post("/ask", response_model=AnswerOut)
def ask_knowledge(
    body: QuestionIn,
    request: Request,
    user: dict = Depends(require_role("operator", "engineer", "planner", "admin")),
):
    eng = _get_engine(request)
    res = eng.ask(body.question, filters=body.filters)
    return AnswerOut(**res)


@router.get("/ask/stream")
def ask_knowledge_stream(
    question: Annotated[str, Query(min_length=1, max_length=2000)],
    request: Request,
    user: dict = Depends(require_role("operator", "engineer", "planner", "admin")),
):
    eng = _get_engine(request)
    res = eng.ask(question)

    def _event_gen():
        words = res["answer"].split(" ")
        for i in range(0, len(words), 6):
            chunk = " ".join(words[i : i + 6]) + (" " if i + 6 < len(words) else "")
            yield f"event: token\ndata: {json.dumps({'token': chunk})}\n\n"
        yield f"event: done\ndata: {json.dumps(res)}\n\n"

    return StreamingResponse(_event_gen(), media_type="text/event-stream")


@router.get("/documents", response_model=DocListOut)
def list_documents(
    request: Request,
    user: dict = Depends(require_role("engineer", "admin")),
):
    eng = _get_engine(request)
    items = [
        DocOut(
            doc_id=d["doc_id"],
            title=d["doc_title"],
            version=d["version"],
            effective=d["effective"],
            status=d["status"],
        )
        for d in eng.documents
    ]
    return DocListOut(items=items)


@router.post("/documents", response_model=DocOut, status_code=201)
def register_document(
    body: DocIn,
    request: Request,
    user: dict = Depends(require_role("admin")),
):
    eng = _get_engine(request)
    doc_id = f"DOC-{uuid.uuid4().hex[:6].upper()}"
    doc = {
        "doc_id": doc_id,
        "doc_title": body.title,
        "version": body.version,
        "effective": body.effective,
        "status": "current",
    }
    eng.manifest.setdefault("documents", []).append(doc)
    return DocOut(
        doc_id=doc_id,
        title=body.title,
        version=body.version,
        effective=body.effective,
        status="current",
    )
