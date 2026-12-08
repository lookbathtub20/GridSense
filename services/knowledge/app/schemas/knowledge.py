from typing import Any, Optional
from pydantic import BaseModel, Field


class QuestionIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    filters: Optional[dict[str, Any]] = None


class CitationOut(BaseModel):
    document: str
    section: str
    page: int
    score: float
    snippet: str
    doc_title: Optional[str] = None
    chunk_id: Optional[str] = None


class AnswerOut(BaseModel):
    answer: str
    refused: bool
    reason: Optional[str] = None
    citations: list[CitationOut]
    index_version: str


class DocOut(BaseModel):
    doc_id: str
    title: str
    version: str
    effective: str
    status: str


class DocListOut(BaseModel):
    items: list[DocOut]


class DocIn(BaseModel):
    title: str = Field(min_length=1)
    version: str = Field(min_length=1)
    effective: str = Field(min_length=1)
