"""生成 LexFin 系统架构图（SVG），供浏览器无头渲染成 PNG。"""
import os

W, H = 1680, 1250
BG = "#f5f7fb"
C_TEXT = "#0f172a"
C_SUB = "#475569"
C_MUTED = "#64748b"

BANDS = [
    # (y, h, 编号, 名称, fill, stroke)
    (96, 84, "①", "用户层", "#eaf1fe", "#b6caf3"),
    (204, 84, "②", "接入层", "#e9f6ea", "#b5d9b7"),
    (312, 104, "③", "应用层", "#e6f0fd", "#aecdf0"),
    (444, 300, "④", "RAG 链路", "#fdf3e6", "#eec9a0"),
    (768, 78, "⑤", "模型增强", "#f2ecfd", "#cbb6ee"),
    (870, 120, "⑥", "数据存储", "#e6f5f7", "#a5d2db"),
    (1014, 88, "⑦", "入库管线", "#f6efe7", "#d9c3a8"),
    (1130, 76, "⑧", "运行验证", "#f0f1f5", "#c9cad4"),
]

out = []
out.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="Microsoft YaHei, PingFang SC, sans-serif">')
out.append(f'<rect width="{W}" height="{H}" fill="{BG}"/>')
out.append('''<defs>
<marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
  <path d="M 0 0 L 10 5 L 0 10 z" fill="#7c8ba1"/>
</marker>
<filter id="shadow" x="-20%" y="-20%" width="140%" height="140%">
  <feDropShadow dx="0" dy="1.5" stdDeviation="2" flood-color="#94a3b8" flood-opacity="0.28"/>
</filter>
</defs>''')

# 标题
out.append(f'<text x="56" y="48" font-size="27" font-weight="700" fill="{C_TEXT}">LexFin 金融制度知识问答系统 · 系统架构</text>')
out.append(f'<text x="56" y="76" font-size="13.5" fill="{C_MUTED}">基于 RAG 的银行 / 证券 / 保险制度问答　·　2026-11-03　·　全栈 Docker Compose 部署（6 容器）　·　数据：16 文档 / 950 切片 / 1225 知识点 / 2175 向量</text>')


def band(y, h, num, name, fill, stroke):
    out.append(f'<rect x="40" y="{y}" width="{W-80}" height="{h}" rx="12" fill="{fill}" stroke="{stroke}" stroke-width="1.2"/>')
    out.append(f'<text x="60" y="{y+30}" font-size="15" font-weight="700" fill="#1e293b">{num}</text>')
    out.append(f'<text x="88" y="{y+30}" font-size="13" font-weight="700" fill="#1e293b">{name}</text>')
    out.append(f'<line x1="60" y1="{y+42}" x2="164" y2="{y+42}" stroke="{stroke}" stroke-width="1"/>')


def box(x, y, w, h, title, subs=(), fill="#ffffff", stroke="#cbd5e1", tsize=13.5, ssize=10.6, bold=True):
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="9" fill="{fill}" stroke="{stroke}" stroke-width="1.2" filter="url(#shadow)"/>')
    cx = x + w / 2
    subs = list(subs)
    total = 20 + len(subs) * 13.5
    ty = y + (h - total) / 2 + 14
    weight = "700" if bold else "400"
    out.append(f'<text x="{cx}" y="{ty}" font-size="{tsize}" font-weight="{weight}" fill="{C_TEXT}" text-anchor="middle">{title}</text>')
    for i, s in enumerate(subs):
        out.append(f'<text x="{cx}" y="{ty + 16 + i * 13.5}" font-size="{ssize}" fill="{C_SUB}" text-anchor="middle">{s}</text>')


def arrow(x1, y1, x2, y2, label=None, color="#7c8ba1", lx=None, ly=None):
    out.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="1.6" marker-end="url(#arrow)"/>')
    if label:
        out.append(f'<text x="{lx if lx is not None else (x1+x2)/2}" y="{ly if ly is not None else (y1+y2)/2 - 5}" font-size="10" fill="{C_MUTED}" text-anchor="middle">{label}</text>')


def hpath(x1, y1, x2, y2, mid_y, label=None):
    out.append(f'<path d="M {x1} {y1} L {x1} {mid_y} L {x2} {mid_y} L {x2} {y2}" fill="none" stroke="#7c8ba1" stroke-width="1.6" marker-end="url(#arrow)"/>')
    if label:
        out.append(f'<text x="{(x1+x2)/2}" y="{mid_y - 6}" font-size="10" fill="{C_MUTED}" text-anchor="middle">{label}</text>')


for y, h, num, name, fill, stroke in BANDS:
    band(y, h, num, name, fill, stroke)

# ① 用户层
box(180, 108, 300, 60, "浏览器 / 移动端", ["Vue 3 + Vite SPA · 路由守卫", "登录态 JWT · SSE 流式渲染"], fill="#f8fbff", stroke="#a9c4ee")
chips = ["智能问答", "检索中心", "文档管理", "知识点库", "我的收藏"]
chips_subs = ["流式答案 · 引用卡片", "混合检索 · Top-K", "上传 / 解析 / 重解析", "1225 条 · 覆盖度", "消息 / 反馈收藏"]
for i, (c, s) in enumerate(zip(chips, chips_subs)):
    box(496 + i * 214, 108, 200, 60, c, [s], fill="#ffffff", stroke="#c7d7f0", tsize=13, ssize=10)

# ② 接入层
box(180, 216, 700, 60, "Nginx（前端容器 · :8080）", ["静态资源 + SPA 回退", "index.html no-store · assets 7 天 immutable"], fill="#f9fdfa", stroke="#b5d9b7")
box(904, 216, 728, 60, "反向代理  /api/*  →  backend:8000", ["proxy_buffering off · X-Accel-Buffering: no", "SSE 长连接（问答流式输出）"], fill="#f9fdfa", stroke="#b5d9b7")

# ③ 应用层
mods = [
    ("认证与权限", ["JWT · RBAC 三档", "admin / editor / viewer"]),
    ("文档管理", ["上传 / 解析 / 重解析", "切片浏览与下载"]),
    ("知识点导入", ["1225 条 · 引用回定位", "歧义保护 · 人工确认"]),
    ("检索接口", ["混合检索 Top-K", "向量 / BM25 / 双路"]),
    ("问答（SSE）", ["DeepSeek 流式", "[n] 角标 + 引用"]),
    ("收藏与反馈", ["点赞 / 点踩", "会话与消息"]),
    ("健康检查", ["MySQL / Milvus", "LLM / Embedding"]),
]
for i, (t, s) in enumerate(mods):
    box(180 + i * 208, 328, 196, 72, t, s, fill="#f7fbff", stroke="#aecdf0", tsize=12.5, ssize=9.8)

# ④ RAG 链路
r1 = [
    ("查询理解 analyze", ["停用词 + 口语词过滤", "金融词典 · 条号 / 文号线索"]),
    ("检索式扩展（LLM）", ["2~3 条原文式检索式", "4s 超时 · 失败降级单查询"]),
    ("混合检索（双通道）", ["向量 BGE Top20 ‖ BM25 Top20", "jieba 中文分析器 · 并行"]),
    ("RRF 融合", ["向量 0.6 : 关键词 0.4", "多变体权重 1.0 / 0.8 / 0.65"]),
]
r2 = [
    ("去重 + 加成", ["同条最多 2 片 · 让位知识点", "线索 ×1.5 · 知识点 ×1.15"]),
    ("重排（可选）", ["bge-reranker-base", "默认关闭 · min_score 0.35"]),
    ("提示词 + 生成", ["Top-5 条文作上下文", "DeepSeek 流式（SSE）"]),
    ("引用校验 / 判定", ["answered / partial / refused", "[n] 角标与条号校验"]),
]
fills = "#fffaf2", "#eec9a0"
for i, (t, s) in enumerate(r1):
    box(180 + i * 384, 460, 300, 78, t, s, fill="#fffdf9", stroke="#e8c49a", tsize=13, ssize=10)
for i, (t, s) in enumerate(r2):
    box(180 + i * 384, 576, 300, 78, t, s, fill="#fffdf9", stroke="#e8c49a", tsize=13, ssize=10)
for i in range(3):
    arrow(480 + i * 384, 499, 560 + i * 384, 499)
    arrow(480 + i * 384, 615, 560 + i * 384, 615)
hpath(1482, 538, 330, 576, 556, "线索/候选集 → 去重与判定")
out.append(f'<text x="834" y="712" font-size="11" fill="#b45309" text-anchor="middle">60 题口语评测：hit@10 1.000 · hit@1 0.833 · MRR 0.880 · 平均 3.0s（热态检索 0.7s + 扩展 2.3s）</text>')

# ⑤ 模型与增强
m5 = [
    ("DeepSeek chat（API）", ["LLM_PROVIDER=openai_compatible", "temperature 0.1 · max_tokens 800"]),
    ("BGE-large-zh-v1.5", ["本地 CPU · dim 1024", "查询侧加指令前缀"]),
    ("BGE-reranker-base", ["已下载 1.1GB", "rerank_enabled=false（默认）"]),
    ("同义词 / 扩展缓存", ["22 条口语→术语替换", "LRU 256 · 超时降级"]),
]
for i, (t, s) in enumerate(m5):
    box(180 + i * 364, 780, 344, 56, t, s, fill="#fbf8ff", stroke="#cbb6ee", tsize=12.5, ssize=9.8)

# ⑥ 数据存储
m6 = [
    ("MySQL 8（:3307）", ["文档 / 切片 / 知识点", "会话 · ft_kp ngram 索引"]),
    ("Milvus 2.5.10（:19530）", ["finrag_embedding_v1 2175", "finrag_bm25_v1 2175"]),
    ("MinIO 对象存储", ["原始 PDF 原文", "15 份制度文件"]),
    ("etcd", ["Milvus 元数据", "与协调服务"]),
    ("data/models", ["HF 缓存 · 离线加载", "HF_HUB_OFFLINE=1"]),
]
for i, (t, s) in enumerate(m6):
    box(180 + i * 298, 882, 262, 96, t, s, fill="#f7fdfe", stroke="#a5d2db", tsize=12.5, ssize=9.8)

# ⑦ 入库管线
m7 = [
    ("上传 PDF", ["registry 元数据 · 7s 限流", "15 份 → 16 文档"]),
    ("解析 pdfplumber", ["正文抽取 · 页内切片", "表格处会截断（已知）"]),
    ("切片 + 向量化", ["950 片 · BGE 1024", "64 条/批 批量嵌入"]),
    ("双写索引", ["向量集合 + BM25 集合", "失败仅告警（需巡检）"]),
    ("知识点导入", ["1225 条 · published+passed", "引用回定位 · 三级兜底"]),
]
for i, (t, s) in enumerate(m7):
    box(180 + i * 288, 1026, 252, 64, t, s, fill="#fdfaf6", stroke="#d9c3a8", tsize=12.5, ssize=9.8)
    if i < 4:
        arrow(432 + i * 288, 1058, 464 + i * 288, 1058)

# ⑧ 运行验证
m8 = [
    ("一键启动", ["scripts/start.ps1 · 自动拉起 Docker", "双栈互斥 · 探活 · 开浏览器"]),
    ("健康检查", ["GET /api/v1/health", "MySQL / Milvus / LLM / Embedding"]),
    ("60 题口语评测", ["build_eval_set.py 造题", "eval_retrieval.py 任意组合 A/B"]),
    ("156 项单元测试", ["pytest tests/unit", "全绿 · 含 BM25 / 扩展 / 同义词"]),
]
for i, (t, s) in enumerate(m8):
    box(180 + i * 364, 1142, 344, 52, t, s, fill="#f7f8fb", stroke="#c9cad4", tsize=12.5, ssize=9.8)

# 跨层箭头
arrow(330, 180, 330, 202, "HTTP :8080", lx=392, ly=196)
arrow(330, 288, 330, 310, "/api 反代", lx=392, ly=304)
arrow(330, 416, 330, 458, "检索 / 问答调用", lx=414, ly=440)
arrow(1100, 744, 1100, 778, "LLM / Embedding", lx=1196, ly=762)
arrow(534, 870, 534, 744, "读写索引 / 检索", lx=534, ly=858, color="#8a99ad")
arrow(1400, 1014, 1400, 992, "入库", lx=1436, ly=1006)

out.append("</svg>")

svg = "\n".join(out)
from pathlib import Path as _Path
OUT_DIR = str(_Path(__file__).resolve().parent.parent / "reports")
os.makedirs(OUT_DIR, exist_ok=True)
with open(os.path.join(OUT_DIR, "LexFin_系统架构图.svg"), "w", encoding="utf-8") as f:
    f.write(svg)

html = f'''<!doctype html><html><head><meta charset="utf-8"><style>
html,body{{margin:0;padding:0;background:{BG};}}
</style></head><body>{svg}</body></html>'''
with open(os.path.join(OUT_DIR, "LexFin_系统架构图.html"), "w", encoding="utf-8") as f:
    f.write(html)
print("written", os.path.abspath(__file__))
