"""FastAPI 应用入口（docs/02 §7）。

中间件链：CORS → request_id → 访问日志 → （限流为依赖）→ 全局异常处理；
启动钩子：seed（管理员/知识库/配置）+ Milvus 集合初始化 + 模型/连接预热。
"""
from __future__ import annotations

import asyncio
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger

from app.api.v1 import api_router
from app.core.config import settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import set_request_id, setup_logging

setup_logging(settings.log_level)

app = FastAPI(
    title="基于 RAG 的金融制度类知识问答系统",
    description="FinRAG 后端 API（契约见 docs/06-后端接口设计.md）",
    version=settings.app_version,
    docs_url="/docs",
    openapi_url="/openapi.json",
)

# --------------------------------------------------------------------------- #
#  中间件链
# --------------------------------------------------------------------------- #
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    """request_id 生成/透传 + 访问日志（docs/02 §7.3）。"""
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
    set_request_id(request_id)
    request.state.request_id = request_id
    start = time.perf_counter()
    response = await call_next(request)
    elapsed = (time.perf_counter() - start) * 1000
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "{} {} -> {} {:.0f}ms",
        request.method,
        request.url.path,
        response.status_code,
        elapsed,
    )
    return response


register_exception_handlers(app)

# --------------------------------------------------------------------------- #
#  路由
# --------------------------------------------------------------------------- #
app.include_router(api_router, prefix=settings.api_prefix)


@app.get("/", include_in_schema=False)
def root():
    return {
        "name": settings.app_name,
        "version": settings.app_version,
        "docs": "/docs",
        "health": f"{settings.api_prefix}/health",
    }


# --------------------------------------------------------------------------- #
#  启动钩子
# --------------------------------------------------------------------------- #
@app.on_event("startup")
async def on_startup() -> None:
    from app.db.init_milvus import init_milvus
    from app.db.seed import seed_all
    from app.db.session import session_scope

    try:
        with session_scope() as db:
            seed_all(db)
        logger.info("种子数据初始化完成")
    except Exception as exc:
        logger.error("种子数据初始化失败（数据库可能未就绪）: {}", exc)

    try:
        init_milvus()
    except Exception as exc:
        logger.error("Milvus 初始化失败: {}", exc)

    await _warmup_models()
    _start_keepalive()
    _start_news_scheduler()


_keepalive_task = None
_news_task = None


def _start_keepalive() -> None:
    global _keepalive_task
    if _keepalive_task and not _keepalive_task.done():
        return
    _keepalive_task = asyncio.create_task(_keepalive_loop())


async def _keepalive_loop() -> None:
    """Ollama 模型常驻：定时续期 keep_alive。

    Ollama 默认空闲 5 分钟卸载模型，下一次提问要多付 1s+ 的加载时间；
    每 llm_keepalive_interval_s 续期一次即可消除这部分冷启动。
    """
    from app.rag.llm import get_llm

    while True:
        try:
            fn = getattr(get_llm(), "keep_alive", None)
            if fn is not None:
                ms = await fn(settings.llm_keep_alive)
                if ms:
                    logger.debug("Ollama keep-alive 续期 {:.0f}ms", ms)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 保活失败不影响主流程
            logger.warning("Ollama keep-alive 续期失败: {}", exc)
        await asyncio.sleep(settings.llm_keepalive_interval_s)


def _start_news_scheduler() -> None:
    """后台定时刷新近期金融资讯（外部公开源；失败不影响主服务）。"""
    global _news_task
    if not settings.news_enabled:
        logger.info("金融资讯后台刷新已关闭（NEWS_ENABLED=false）")
        return
    if _news_task and not _news_task.done():
        return
    from app.services.news import news_scheduler_loop

    _news_task = asyncio.create_task(news_scheduler_loop())


@app.on_event("shutdown")
async def on_shutdown() -> None:
    global _keepalive_task, _news_task
    if _keepalive_task and not _keepalive_task.done():
        _keepalive_task.cancel()
    if _news_task and not _news_task.done():
        _news_task.cancel()


async def _warmup_models() -> None:
    """启动预热（首 token 优化 A1 / A6，见 reports/首token问题诊断与方案清单）。

    A1：启动时就加载 embedding 权重并跑一次编码。否则第一个问句要额外付
        「加载 1.3 GB 权重 + 首次推理」的成本（实测冷启动首 token 27 s）。
    A6：发一次 1-token 请求建立 LLM 连接，吃掉首个请求的 DNS/TLS/鉴权开销。

    预热失败只告警：服务仍然可用，只是第一个请求会慢。
    """
    if not settings.startup_warmup_enabled:
        logger.info("启动预热已关闭（STARTUP_WARMUP_ENABLED=false）")
        return

    from app.rag.embedder import get_embedder
    from app.rag.llm import get_llm
    from app.rag.query_rewriter import analyze

    started = time.perf_counter()
    try:
        embedder = await asyncio.to_thread(get_embedder)
        probe = f"{settings.embedding_query_instruction}{settings.app_name}预热"
        await asyncio.to_thread(embedder.encode, [probe])
        # jieba 首次分词要加载词典（约 0.6~1s），同样不该让第一个用户付
        await asyncio.to_thread(analyze, "预热分词器")
        logger.info(
            "Embedding/分词器预热完成 {:.0f}ms（provider={} model={} local_files_only={}）",
            (time.perf_counter() - started) * 1000,
            settings.embedding_provider,
            settings.embedding_model,
            settings.embedding_local_files_only,
        )
    except Exception as exc:
        logger.error("Embedding 预热失败（不影响可用性，首问会变慢）: {}", exc)

    if settings.rerank_enabled:
        rr_started = time.perf_counter()
        try:
            from app.rag.retriever.reranker import get_reranker

            reranker = await asyncio.to_thread(get_reranker)
            awarmup_fn = getattr(reranker, "awarmup", None)
            warmup_fn = getattr(reranker, "warmup", None)
            if awarmup_fn is not None:
                await awarmup_fn()
            elif warmup_fn is not None:
                await asyncio.to_thread(warmup_fn)
            logger.info(
                "Reranker 预热完成 {:.0f}ms（provider={} class={} quantize={} max_length={} conditional={}）",
                (time.perf_counter() - rr_started) * 1000,
                settings.rerank_provider,
                type(reranker).__name__,
                settings.rerank_quantize,
                settings.rerank_max_length,
                settings.rerank_conditional_enabled,
            )
        except Exception as exc:
            logger.warning("Reranker 预热失败（不影响可用性）: {}", exc)

    if (settings.llm_provider or "").lower() == "fake":
        return
    started = time.perf_counter()
    try:
        llm = get_llm()
        prewarm = getattr(llm, "prewarm", None)
        if prewarm is None:
            return
        await asyncio.wait_for(prewarm(), timeout=settings.llm_warmup_timeout)
        logger.info(
            "LLM 连接预热完成 {:.0f}ms（model={}）",
            (time.perf_counter() - started) * 1000,
            settings.llm_model,
        )
    except Exception as exc:
        logger.warning("LLM 预热失败（不影响可用性）: {}", exc)
