"""检索接口（docs/06 §5.7）：POST /retrieve 混合检索 + GET /search 关键词检索。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.core.response import success
from app.models.user import User
from app.core.constants import Role
from app.core.deps import require_role
from app.rag.article_match import first_hit
from app.schemas.qa import DiagnosisRequest, RetrieveRequest
from app.services.retrieval_diagnosis import diagnose
from app.services.retrieval import retrieval_service

router = APIRouter(tags=["06 Retrieve"])


@router.post("/retrieve")
async def retrieve(
    payload: RetrieveRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await retrieval_service.retrieve(db, payload.model_dump(exclude={"target"}))
    if payload.target:
        result["target_rank"] = first_hit(result["items"], payload.target.doc_title, payload.target.article_no)
    return success(result)


@router.post("/retrieve/diagnose")
async def diagnose_retrieval(
    payload: DiagnosisRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(Role.editor)),
):
    return success(await diagnose(db, payload))


@router.get("/search")
async def search(
    q: str = Query(..., min_length=1, max_length=500),
    kb_id: Optional[int] = None,
    category: Optional[str] = None,
    timeliness: Optional[str] = None,
    page: int = Query(1, ge=1),
    size: int = Query(10, ge=1, le=100),
    mode: str = Query("keyword"),
    highlight: bool = True,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """关键词检索便捷版（无 LLM，P95 ≤ 500ms）；highlight 结果已做 HTML 转义。"""
    return success(
        await retrieval_service.search(
            db, q, kb_id=kb_id, page=page, size=size, mode=mode,
            highlight=highlight, category=category, timeliness=timeliness,
        )
    )
