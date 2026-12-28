"""
全局配置（pydantic-settings 单例）

所有可变项均来自 .env（见 deploy/.env.example 与 docs/08），
代码中禁止出现裸常量（端口、维度、chunk 参数、模型名、Top-K 等）。
"""
from __future__ import annotations

from functools import lru_cache
from typing import List, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """应用配置。字段名与 deploy/.env.example 一一对应（大写环境变量映射小写字段）。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---------------------------------------------------------------- 0. 通用
    app_env: str = "development"
    app_version: str = "1.0.0"
    app_name: str = "finrag"
    log_level: str = "INFO"
    api_prefix: str = "/api/v1"
    cors_origins: str = "http://localhost:8080,http://localhost:5173"

    secret_key: str = "CHANGE_ME_please_generate_a_random_32_byte_hex_string"
    access_token_expire_minutes: int = 480
    jwt_algorithm: str = "HS256"

    # 启动预热（首 token 优化 A1/A6）：起服务时把 embedding 模型权重、LLM 连接
    # 提前建好，避免第一个用户请求替全体用户付冷启动成本。
    startup_warmup_enabled: bool = True

    seed_admin_username: str = "admin"
    seed_admin_password: str = "Admin@123"
    seed_admin_real_name: str = "系统管理员"
    # 管理员生成的编辑邀请码有效期（默认 1 天；生成新码后旧码立即失效）
    editor_invite_code_ttl_hours: int = 24

    # ---------------------------------------------------------------- 1. MySQL
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_database: str = "finrag"
    mysql_user: str = "finrag"
    mysql_password: str = "finrag_pass_2025"
    mysql_charset: str = "utf8mb4"
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_echo: bool = False

    # ---------------------------------------------------------------- 2. Milvus
    milvus_host: str = "127.0.0.1"
    milvus_port: int = 19530
    milvus_collection: str = "finrag_embedding_v1"
    milvus_alias: str = "finrag_embedding"
    milvus_index_type: str = "HNSW"
    milvus_metric_type: str = "COSINE"
    milvus_hnsw_m: int = 16
    milvus_hnsw_ef_construction: int = 200
    milvus_search_ef: int = 64
    milvus_timeout: int = 10

    # ---------------------------------------------------------------- 3. LLM
    llm_provider: str = "openai_compatible"
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = "sk-CHANGE_ME"
    llm_model: str = "deepseek-chat"

    llm_fallback_enabled: bool = True
    llm_fallback_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    llm_fallback_api_key: str = "sk-CHANGE_ME"
    llm_fallback_model: str = "qwen-plus"
    # P0 一致性：制度问答要「同问同答」，生成温度固定 0（原 0.1 会让措辞、
    # 引用密度、可信度在证据相同的情况下漂移）。改写/扩展本来就传 0.0。
    llm_temperature: float = 0.0
    llm_max_tokens: int = 800
    llm_timeout: int = 20
    llm_ttft_timeout: int = 5
    llm_daily_token_budget: int = 2_000_000
    llm_max_concurrency: int = 5
    # 延迟对冲（A7）：主渠道迟迟不出首字时才并发启动备用渠道，先出首字者胜出。
    # 正常请求零额外调用；只在本地模型卡顿时用云端补救，避免全程并发的重复计费。
    # 未配置备用渠道（LLM_FALLBACK_ENABLED=false）时自动退化为顺序降级。
    llm_hedge_enabled: bool = True
    llm_hedge_delay_ms: int = 1200
    # 启动时发一次 1-token 请求预热连接（A6），超时后放弃、不阻塞启动
    llm_warmup_timeout: int = 30

    # ---------------------------------------------------------------- 4. Embedding
    embedding_provider: str = "local"          # local / cloud / fake
    embedding_model: str = "BAAI/bge-large-zh-v1.5"
    embedding_dim: int = 1024
    embedding_device: str = "cpu"
    embedding_batch_size: int = 32
    embedding_max_length: int = 512
    embedding_normalize: bool = True
    embedding_cache_dir: str = "/data/models"
    # 只读本地缓存加载（A1）：True 时不访问 HF Hub 元数据，省掉每次启动/懒加载
    # 的联网等待（实测本地已缓存模型仍会先花几秒做 hub 请求）；
    # 本地加载失败会自动回退联网下载，见 app/rag/embedder.py。
    embedding_local_files_only: bool = True
    # 固定 torch 线程数（A1）：检索时会同时编码 1+3 条检索式，默认吃满 16 线程
    # 会互相抢核。这台机器实测单条 702ms/4 条并行 2818ms（16 线程）→ 405/1286ms（4 线程）。
    # 0 表示不干预 torch 默认值。
    embedding_num_threads: int = 4
    # 动态 int8 量化（首 token 优化 B1）：bge-large-zh 在 4 线程 CPU 上编码
    # 21 token 约 965ms，已在算力上限（调线程 4→8 无收益、16 更慢 2511ms）。
    # 实测 quantize_dynamic 后单条约 186ms（5.2x），与 fp32 向量余弦 0.96~0.97，
    # 真实语料 top-5 重合见 docs/05 §10.1 的 A/B 记录。
    # 注意：切换后必须重跑 scripts/reindex_all.py，查询与文档向量必须同一空间。
    embedding_quantize: bool = False
    # 查询侧指令前缀（docs/05 §2.4）：bge 官方建议给「短查询」加指令前缀，
    # 只在 encode_query 侧拼接，文档/知识点入库向量不受影响。
    # 60 条口语化评测集实测：hit@1 0.633 → 0.717（docs/05 §2.5）。
    embedding_query_instruction: str = "为这个句子生成表示以用于检索相关文章："

    # ---------------------------------------------------------------- 5. Rerank
    rerank_enabled: bool = False
    rerank_provider: str = "local"  # local / api / race
    rerank_model: str = "BAAI/bge-reranker-base"
    rerank_quantize: bool = True  # CPU 动态 int8 量化（加速 3~5x）
    rerank_max_length: int = 160  # 精排截断长度（160 tokens 兼顾条文核心句与 CPU 延迟）
    rerank_min_score: float = 0.35
    rerank_top_n: int = 5
    # 重排前先多取候选：默认 6 条，配合 max_length=160 将 CPU 精排压至 ~0.5s
    rerank_candidate_top_k: int = 6
    # 条件触发重排（方案 A）：初检高置信或结构化线索精确命中时 0ms 跳过，
    # 仅对口语问/分数焦灼的候选池触发重排
    rerank_conditional_enabled: bool = True
    rerank_skip_vector_sim: float = 0.68
    rerank_skip_min_score_norm: float = 0.015
    rerank_skip_margin_ratio: float = 0.15
    # 并行竞速（RERANK_PROVIDER=race）本地启动延迟：0 = 本地与云端严格同时开跑；
    # >0 = 云端超时该毫秒数后再补发本地（类似 LLM 延迟对冲，高并发时可省 CPU）
    rerank_race_local_delay_ms: int = 0
    rerank_api_url: str = ""
    rerank_api_key: str = ""
    rerank_api_model: str = "BAAI/bge-reranker-v2-m3"
    rerank_api_timeout: int = 5
    # 云端重排独立分数下限：bge-reranker-v2-m3 的 sigmoid 分布更尖锐，
    # 口语提问对法规原文的相关条文得分常在 0.12~0.30（无关项通常 <0.05）
    rerank_api_min_score: float = 0.10

    # ---------------------------------------------------------------- 6. 检索
    vector_top_k: int = 20
    keyword_top_k: int = 20

    # 关键词通道后端（docs/05 §3.2.1）：mysql = ngram FULLTEXT（旧），bm25 = Milvus 2.5 原生 BM25
    keyword_backend: str = "bm25"
    bm25_collection: str = "finrag_bm25_v1"
    bm25_analyzer: str = "chinese"  # Milvus analyzer：chinese = jieba 分词 + 中文标点过滤
    bm25_dual_write: bool = True  # 入库时同步写 BM25 集合，便于随时切换后端
    final_top_n: int = 3  # 默认引用条数：4→3，进一步缩短 prefill 以降低首字延迟
    rrf_k: int = 60
    rrf_w_vector: float = 0.6
    rrf_w_keyword: float = 0.4
    rrf_ref: float = 0.0164  # K=60 时单通道首名 1/(60+1)，避免正确命中被归一化为低分
    retrieval_min_score: float = 0.30
    qa_min_vector_similarity: float = Field(0.0, ge=0.0, le=1.0)
    # 多路扩展稀释 RRF score_norm 时的语义直通保护：若候选池最高向量余弦 ≥ 该阈值，
    # 不在前置阶段一刀切拒答，交由下游 LLM 与 coverage 覆盖度检测做精确裁决。
    qa_pre_refuse_bypass_vector_sim: float = Field(0.58, ge=0.0, le=1.0)

    # -------------------------------------------------- 6.1 拒答后的「无覆盖」识别（docs/05 §5.1）
    # 模型已明确拒答时，判断「库里根本没有这个主题」还是「有相关条文但没答上」。
    # 判据不依赖分词（jieba 切不出「非银行支付机构」这类长实体），改用
    # 问题内容 4-gram 在证据文本中的命中率（containment）。
    coverage_check_enabled: bool = True
    coverage_gram: int = 4
    # 命中率低于该阈值判无覆盖；实测无关证据（《商业银行资本管理办法》 vs 支付机构问题）≈ 0，
    # 相关证据通常会共享「客户尽职调查」这类成串短语，命中率 ≥ 0.3。
    coverage_min_containment: float = 0.20
    # 问题内容不足该字数时不下判断（如「LCR是什么」），按有覆盖处理，宁可少判不误判。
    coverage_min_question_chars: int = 8

    timeliness_weight_effective: float = 1.00
    timeliness_weight_amended: float = 0.90
    timeliness_weight_unknown: float = 0.80
    timeliness_weight_repealed: float = 0.50

    # ---------------------------------------------------------------- 7. Prompt/多轮
    prompt_version: str = "v1.3"
    max_context_chars: int = 4000
    # 7.1 观测口径与回答风格开关（两者互相独立，可分别开关）
    # ① 计时口径：开启后在 latency_detail 补 streamed_chars / gen_ms / otps，
    #    前端把「耗时」拆成「首字 · 生成 · 字数」；关闭则退回旧的单一总时长展示。
    answer_metrics_enabled: bool = True
    # ② 结论先行精简回答：开启后系统提示追加「先结论、要点化、正文限长」要求，
    #    压长回答的生成段耗时；关闭则用 v1.2 原始提示词（两种回答都保留条号引用）。
    answer_style_enabled: bool = False
    answer_style_max_chars: int = 300
    multi_turn_enabled: bool = True
    multi_turn_history_size: int = 3
    # 首 token 优化 A3：改写与扩展都是流式前的非流式 LLM 调用，必须给硬上限。
    # 实测 DeepSeek（deepseek-chat，max_tokens=100/160）：改写 ~900ms、扩展 ~800ms。
    # 原值 800/4000 的问题是「改写常年超时悄悄降级、扩展尾巴能等 4 秒」，
    # 现统一压到 1200ms：既覆盖实测耗时，又砍掉 4 秒级长尾；超时降级为原查询单路检索。
    query_rewrite_timeout_ms: int = 1200
    query_vector_cache_size: int = 500
    # 首 token 优化 ③：寒暄/能力咨询直接回固定话术，不检索不调模型。
    # 判据极窄（去标点后整句等于「你好」「谢谢」这类，且 ≤12 字），
    # 关闭后这些输入照旧走完整 RAG 链路（会被检出无关条文，且要 1~2 秒）。
    smalltalk_shortcut_enabled: bool = True

    # 口语化提问的检索式扩展（docs/05 §2.4）：LLM 改写为制度原文表述后多路召回
    query_expansion_enabled: bool = True
    query_expansion_max_queries: int = 3
    # 首 token 优化 A3：扩展是流式前的非流式 LLM 调用，等它 4s 不如不等。
    # 实测 ~800ms，压到 1200ms；超时按单条原查询降级检索（召回略降，但首字有保底）。
    query_expansion_timeout_ms: int = 1200
    query_expansion_weight: float = 0.8
    query_expansion_max_chars: int = 80
    # P0 一致性：扩展式持久化缓存（SQLite，重启不丢）。同一问题的证据集因此稳定；
    # 原实现只有进程内 OrderedDict，重启/淘汰后会重新生成，导致引用条文漂移。
    query_expansion_cache_ttl_hours: int = 720
    # 首 token 优化 ②（竞速）+ ④（预编码重叠）：只等扩展式 race_ms 毫秒，超时就用原问题
    # 单路检索先出答案，扩展继续在后台跑并写入上面的持久化缓存，下一次同问即可命中。
    # 等待期间并行编码原问题（embedder LRU 缓存），两者重叠，故 race_ms 不必留大。
    # race_enabled=false 时退回「等扩展完再检索」的旧行为。
    query_expansion_race_enabled: bool = True
    # 扩展竞速等待：3B 模型扩展实测普遍 >1s，350ms 几乎必然超时，
    # 降到 150ms 把纯等待压掉 200ms；超时后扩展仍在后台补写缓存。
    query_expansion_race_ms: int = 0
    # 纯异步补缓存模式：先 0ms 查本地/SQLite 扩展缓存，命中即用；未命中时不阻塞当前首字，
    # 直接在后台执行扩展并写入缓存供下次提问复用。
    query_expansion_async_only: bool = False

    # P0 一致性：答案级缓存（SQLite）。同键（问题+库+参数+Prompt 版本+模型+索引指纹）
    # 直接回放答案与引用，不再调用 LLM/检索，重复提问首字≈0；只缓存自包含问题。
    # 热点频次准入（借鉴 W-TinyLFU）：同一问题历史累计提问 ≥ answer_cache_min_hits
    # 且答案通过质量门禁（非拒答/非报错/可信度达标）才晋升进入 L1/L2 缓存，
    # 避免一次性长尾提问污染缓存池。
    answer_cache_enabled: bool = True
    answer_cache_min_hits: int = 3
    answer_cache_window_days: int = 30
    answer_cache_min_confidence: float = 0.60
    answer_cache_freq_merge_threshold: float = 0.88
    answer_cache_invalidate_on_dislike: bool = True
    answer_cache_ttl_hours: int = 720
    answer_cache_max_entries: int = 500
    # 相似问题语义缓存（2026-12）：精确键命中不了的「同义改写」问题，用问题向量做相似度
    # 匹配，命中后同样回放答案（不再检索/生成）。
    # backend 可选：sqlite（默认，零依赖）/ faiss / milvus / gptcache / redis / langchain，
    # 每个后端是一个独立实现，便于控制变量法对比；未安装或连不上时自动降级到 sqlite。
    # threshold 是余弦相似度下限（bge-large-zh 归一化向量）。实测（120 条评测集，
    # reports/threshold_calibration.json）：不同答案问题的最近邻相似度 P95≈0.79、P99≈0.90；
    # 人工构造的同义改写对落在 0.65~0.93。0.80 是「召回/误命中」的折中点：
    #   - 调低（0.75）召回更高，但约 16% 的问题存在 ≥0.75 的异答案近邻；
    #   - 调高（0.85）几乎零误命中，但同义改写大多打不中（只适合做精确回放的近似层）。
    answer_cache_semantic_enabled: bool = True
    answer_cache_semantic_backend: str = "sqlite"
    answer_cache_semantic_threshold: float = 0.80
    answer_cache_semantic_top_k: int = 1
    answer_cache_semantic_max_entries: int = 2000
    # 数字护栏：两个问题都带数字且数字集合不同 → 不视为同一问题（「100%」vs「80%」）。
    # 对金融条文问答很关键，默认开启。
    answer_cache_semantic_number_guard: bool = True
    # LLM 复核（GPTCache 的「相似度 + 判定」两步法），默认开启：
    #   第一档 相似度 ≥ threshold（0.80）→ 直接回放，不调用 LLM（快通道）；
    #   第二档 相似度落在 verify_threshold(0.72)~threshold 之间 → 粗筛出候选后让 LLM
    #          判定「是否在问同一件事」，通过才回放（慢通道，多一次 ~0.3~0.8s 轻量调用）。
    # 这样把 0.75 附近的「同义但不够像」也接住，同时不让它直接命中。只想测纯阈值方案时
    # 把它关掉即可。
    answer_cache_semantic_verify: bool = True
    answer_cache_semantic_verify_threshold: float = 0.72
    # 拒答类答案默认不进语义缓存：一条「答不了」的模板被相似问题复用，体验风险高。
    answer_cache_semantic_cache_refusals: bool = False
    # redis / langchain 两个后端共用的 Redis 连接串（需 Redis Stack：带 RediSearch 模块）
    answer_cache_redis_url: str = "redis://127.0.0.1:6379"

    # 细分标签软过滤（app/rag/subcategories.py）：规则路由命中后先扩召回再按标签过滤；
    # 过滤后结果不足 subcategory_min_results 即回退全库，避免误路由导致无引用。
    subcategory_filter_enabled: bool = True
    subcategory_overfetch: float = 2.0
    subcategory_min_results: int = 3

    # 模型常驻：Ollama 默认空闲 5 分钟卸载，冷启动会给首字增加 1s+；
    # 后台定时用官方 keep_alive 续期（仅 Ollama 生效，其它 provider 自动跳过）。
    llm_keep_alive: str = "24h"
    llm_keepalive_interval_s: int = 600

    # ------------------------------------------------- 7.2 金融资讯（外部公开信息）
    # 后台聚合公开渠道的近期金融/监管资讯，默认每 15 分钟刷新一次；仅作资讯参考，
    # 不写入制度知识库，也不作为问答引用来源。
    news_enabled: bool = True
    news_refresh_interval_minutes: int = 15
    news_http_timeout_s: int = 12
    news_max_items: int = 80
    news_max_age_days: int = 30

    # 关键词通道的「口语 → 术语」归一（docs/05 §2.4，开关见 app/rag/synonyms.py）
    synonym_enabled: bool = True
    # 归一后是否追加同义术语。实测「追加」会让 hit@1 从 0.717 掉到 0.667
    # （OR 语义引入噪声），因此默认只做替换，不追加。
    synonym_append_terms: bool = False

    # ---------------------------------------------------------------- 8. 解析/OCR
    data_dir: str = "/data"
    # P0 一致性缓存的落盘目录（答案缓存 / 检索式扩展缓存，SQLite）
    cache_dir: str = "/data/cache"
    upload_dir: str = "/data/uploads"
    ocr_cache_dir: str = "/data/ocr_cache"
    max_file_size_mb: int = 50
    allowed_extensions: str = ".pdf,.docx,.doc,.txt,.md,.png,.jpg,.jpeg,.tiff"

    pdf_text_min_chars: int = 20
    pdf_text_min_chars_per_page: int = 50

    ocr_lang: str = "chi_sim+eng"
    ocr_engine: str = "tesseract"
    ocr_dpi: int = 300
    ocr_psm: int = 6
    ocr_oem: int = 1
    ocr_max_workers: int = 4
    ocr_min_confidence: int = 60
    ocr_page_timeout: int = 30
    paddle_ocr_device: str = "cpu"
    paddle_ocr_cpu_threads: int = 4
    paddle_ocr_enable_mkldnn: bool = False
    paddle_ocr_use_doc_orientation: bool = True
    paddle_ocr_det_model: str = "PP-OCRv5_mobile_det"
    paddle_ocr_rec_model: str = "PP-OCRv5_mobile_rec"
    paddle_ocr_cache_dir: str = "/data/models/paddlex"

    chunk_size: int = 500
    chunk_overlap: int = 80
    chunk_max: int = 800
    chunk_min_merge: int = 120

    # ---------------------------------------------------------------- 9. 限流/安全
    rate_limit_qa_per_minute: int = 20
    rate_limit_upload_per_minute: int = 10
    rate_limit_default_per_minute: int = 120
    password_bcrypt_rounds: int = 12

    # ------------------------------------------------------- 派生属性（只读）
    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def allowed_extension_list(self) -> List[str]:
        return [e.strip().lower() for e in self.allowed_extensions.split(",") if e.strip()]

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @property
    def sqlalchemy_url(self) -> str:
        return (
            f"mysql+pymysql://{self.mysql_user}:{self.mysql_password}"
            f"@{self.mysql_host}:{self.mysql_port}/{self.mysql_database}"
            f"?charset={self.mysql_charset}"
        )

    @property
    def timeliness_weights(self) -> dict:
        """时效加权表（docs/05 §3.3 / docs/03 §4.4）。"""
        return {
            "effective": self.timeliness_weight_effective,
            "amended": self.timeliness_weight_amended,
            "unknown": self.timeliness_weight_unknown,
            "repealed": self.timeliness_weight_repealed,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """进程内单例。"""
    return Settings()


settings: Settings = get_settings()
