"""健康检查与系统接口（docs/06 §5.2）。

/health 不鉴权，供 Docker healthcheck 与运维使用，HTTP 状态始终 200。
"""
from __future__ import annotations

import time
from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import get_current_user, get_db
from app.core.response import success
from app.models.user import User
from app.services.stats import stats_service

router = APIRouter(tags=["00 Health & Config"])

_START_TIME = datetime.now()


@router.get("/health")
def health(db: Session = Depends(get_db)):
    dependencies: dict = {}
    status = "ok"

    # MySQL
    try:
        from app.db.session import ping

        latency = ping()
        dependencies["mysql"] = {"status": "ok", "latency_ms": round(latency, 1)}
    except Exception as exc:
        dependencies["mysql"] = {"status": "error", "message": str(exc)[:200]}
        status = "degraded"

    # Milvus
    try:
        from app.rag.indexer import indexer

        t0 = time.perf_counter()
        entities = indexer.count()
        dependencies["milvus"] = {
            "status": "ok",
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            "collection": settings.milvus_alias,
            "entities": entities,
        }
    except Exception as exc:
        dependencies["milvus"] = {"status": "error", "message": str(exc)[:200]}
        status = "degraded"

    # LLM（轻量探测，不实际调用计费接口）
    llm_fake = (settings.llm_provider or "").lower() == "fake"
    llm_key_ok = bool(settings.llm_api_key) and not settings.llm_api_key.startswith("sk-CHANGE_ME")
    llm_ok = llm_fake or llm_key_ok
    dependencies["llm"] = {
        "status": "ok" if llm_ok else "error",
        "provider": settings.llm_provider,
        "model": "fake-llm" if llm_fake else settings.llm_model,
        "message": None
        if llm_ok
        else "未配置 LLM_API_KEY",
        **({"degraded": "联调用 FakeLLM，回答为固定文本"} if llm_fake else {}),
    }
    if not llm_ok:
        status = "degraded"

    # OCR
    try:
        from app.rag.parser.ocr_engine import ocr_engine

        ok, detail = ocr_engine.available()
        dependencies["ocr"] = (
            {"status": "ok", "engine": settings.ocr_engine, "detail": detail, "langs": settings.ocr_lang.split("+")} if ok
            else {"status": "error", "message": detail}
        )
        if not ok:
            status = "degraded"
    except Exception as exc:
        dependencies["ocr"] = {"status": "error", "message": str(exc)[:200]}
        status = "degraded"

    # Embedding
    dependencies["embedding"] = {
        "status": "ok",
        "provider": settings.embedding_provider,
        "model": "fake-embedder(1024)" if (settings.embedding_provider or "").lower() == "fake" else settings.embedding_model,
        "dim": settings.embedding_dim,
    }

    # 相似问题语义缓存：控制变量实验时要看清「当前跑的是哪个后端、阈值多少、命中率多少」
    try:
        from app.rag import semantic_cache

        dependencies["semantic_cache"] = {"status": "ok", **semantic_cache.stats()}
    except Exception as exc:
        dependencies["semantic_cache"] = {"status": "error", "message": str(exc)[:200]}

    return success(
        {
            "status": status,
            "version": settings.app_version,
            "uptime_seconds": int((datetime.now() - _START_TIME).total_seconds()),
            "dependencies": dependencies,
        }
    )


@router.get("/system/config")
def system_config(user: User = Depends(get_current_user)):
    return success(stats_service.system_config())
