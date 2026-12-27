from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.session import get_db
from packages.knowledge import service
from packages.security.auth import get_current_user
from packages.services.user_service import Principal
from packages.storage.object_store import ObjectStore, get_object_store

router = APIRouter(prefix="/api/v1/knowledge", tags=["企业知识库"])
DB = Annotated[AsyncSession, Depends(get_db)]
User = Annotated[Principal, Depends(get_current_user)]
Identifier = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[\w-]+$")]


class IndexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: Identifier
    file_id: Identifier


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=512)
    source_id: Identifier | None = None
    project_id: Identifier | None = None
    top_k: int = Field(default=3, ge=1, le=10)


class EvaluationCaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    round_no: int = Field(ge=1, le=4)
    query: str = Field(min_length=1, max_length=512)
    expected_answer: str | None = Field(default=None, max_length=2000)
    expected_file_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    must_abstain: bool = False


class EvaluationRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    round_no: int = Field(ge=1, le=4)


    variant: Literal["hybrid", "agentic_no_graph", "agentic"] | None = None
    dataset_round: int | None = Field(default=None, ge=1, le=4)


class EvaluationReviewRequest(BaseModel):
    run_id: Identifier | None = None
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: Literal[
        "correct", "missed_evidence", "wrong_route", "bad_citation",
        "permission", "should_abstain", "other",
    ]
    note: str | None = Field(default=None, max_length=2000)


@router.post("/index")
async def index(
    body: IndexRequest, db: DB, user: User, store: Annotated[ObjectStore, Depends(get_object_store)]
):
    return await service.index_file(db, user, store, body.source_id, body.file_id)


@router.post("/search")
async def search(body: SearchRequest, db: DB, user: User):
    return await service.search(db, user, **body.model_dump())


@router.get("/evidence/{chunk_id}")
async def evidence(chunk_id: str, db: DB, user: User):
    return await service.evidence(db, user, chunk_id)


@router.get("/traces")
async def traces(db: DB, user: User, limit: int = 30):
    return {"items": await service.list_traces(db, user, limit=min(max(limit, 1), 100))}


@router.get("/traces/{trace_id}")
async def trace(trace_id: Identifier, db: DB, user: User):
    items = await service.list_traces(db, user, limit=1, trace_id=trace_id)
    if not items:
        raise HTTPException(404, "未找到该查询记录")
    return items[0]


@router.get("/evaluation/cases")
async def evaluation_cases(round_no: int, db: DB, user: User):
    if round_no not in range(1, 5):
        raise HTTPException(422, "评估轮次必须是 1 到 4")
    return {"items": await service.list_evaluation_cases(db, user, round_no)}


@router.post("/evaluation/cases", status_code=201)
async def create_evaluation_case(body: EvaluationCaseRequest, db: DB, user: User):
    return await service.add_evaluation_case(db, user, **body.model_dump())


@router.patch("/evaluation/cases/{case_id}/review")
async def review_evaluation_case(
    case_id: Identifier, body: EvaluationReviewRequest, db: DB, user: User
):
    return await service.review_evaluation_case(db, user, case_id, body.label, body.note, body.run_id)


@router.post("/evaluation/run")
async def run_evaluation(body: EvaluationRunRequest, db: DB, user: User):
    return await service.run_evaluation(db, user, **body.model_dump())


@router.get("/evaluation/runs")
async def evaluation_runs(db: DB, user: User, limit: int = 20):
    return {"items": await service.list_evaluation_runs(db, user, limit=min(max(limit, 1), 50))}
