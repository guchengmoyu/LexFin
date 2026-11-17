"""生成 LexFin 功能图与数据流图（SVG），供无头 Chrome 渲染成 PNG。

用法：
    python scripts/render_project_diagrams.py
然后按脚本末尾打印的命令渲染 PNG（两张图各一条）。
"""
import os
from pathlib import Path

OUT_DIR = str(Path(__file__).resolve().parent.parent / "reports")

BG = "#f5f7fb"
C_TEXT = "#0f172a"
C_SUB = "#475569"
C_MUTED = "#64748b"
FONT = "Microsoft YaHei, PingFang SC, sans-serif"


class Canvas:
    """极简 SVG 画布：band / box / process / store / entity / arrow / path。"""

    def __init__(self, w, h, title, subtitle):
        self.w, self.h = w, h
        self.out = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" font-family="{FONT}">',
            f'<rect width="{w}" height="{h}" fill="{BG}"/>',
            '''<defs>
<marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
  <path d="M 0 0 L 10 5 L 0 10 z" fill="#7c8ba1"/>
</marker>
<filter id="shadow" x="-20%" y="-20%" width="140%" height="140%">
  <feDropShadow dx="0" dy="1.5" stdDeviation="2" flood-color="#94a3b8" flood-opacity="0.28"/>
</filter>
</defs>''',
            f'<text x="56" y="48" font-size="27" font-weight="700" fill="{C_TEXT}">{title}</text>',
            f'<text x="56" y="76" font-size="13.5" fill="{C_MUTED}">{subtitle}</text>',
        ]

    def band(self, y, h, num, name, fill, stroke):
        self.out += [
            f'<rect x="40" y="{y}" width="{self.w - 80}" height="{h}" rx="12" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.2"/>',
            f'<text x="60" y="{y + 30}" font-size="15" font-weight="700" fill="#1e293b">{num}</text>',
            f'<text x="88" y="{y + 30}" font-size="13" font-weight="700" fill="#1e293b">{name}</text>',
            f'<line x1="60" y1="{y + 42}" x2="164" y2="{y + 42}" stroke="{stroke}" stroke-width="1"/>',
        ]

    def box(self, x, y, w, h, title, subs=(), fill="#ffffff", stroke="#cbd5e1",
            tsize=13.5, ssize=10.6, bold=True, rx=9, dashed=False):
        dash = ' stroke-dasharray="5 3"' if dashed else ""
        self.out.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="1.2" filter="url(#shadow)"{dash}/>'
        )
        cx = x + w / 2
        subs = list(subs)
        total = 19 + len(subs) * 13.5
        ty = y + (h - total) / 2 + 14
        weight = "700" if bold else "400"
        self.out.append(
            f'<text x="{cx}" y="{ty}" font-size="{tsize}" font-weight="{weight}" '
            f'fill="{C_TEXT}" text-anchor="middle">{title}</text>'
        )
        for i, s in enumerate(subs):
            self.out.append(
                f'<text x="{cx}" y="{ty + 16 + i * 13.5}" font-size="{ssize}" '
                f'fill="{C_SUB}" text-anchor="middle">{s}</text>'
            )

    def process(self, x, y, w, h, pid, name, subs=(), fill="#fffdf9", stroke="#e8c49a"):
        self.out.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="14" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="1.4" filter="url(#shadow)"/>'
        )
        cx = x + w / 2
        total = 19 + len(subs) * 13.5
        ty = y + (h - total) / 2 + 15
        self.out.append(
            f'<text x="{cx}" y="{ty}" font-size="13.5" font-weight="700" fill="{C_TEXT}" '
            f'text-anchor="middle">{pid} {name}</text>'
        )
        for i, s in enumerate(subs):
            self.out.append(
                f'<text x="{cx}" y="{ty + 16 + i * 13.5}" font-size="10.2" fill="{C_SUB}" '
                f'text-anchor="middle">{s}</text>'
            )

    def store(self, x, y, w, h, did, name, subs=()):
        self.out += [
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="4" fill="#f7fdfe" '
            f'stroke="#a5d2db" stroke-width="1.2" filter="url(#shadow)"/>',
            f'<line x1="{x}" y1="{y + 9}" x2="{x + w}" y2="{y + 9}" stroke="#a5d2db" stroke-width="1"/>',
            f'<text x="{x + 14}" y="{y + 36}" font-size="13.5" font-weight="700" fill="{C_TEXT}">'
            f'{did} {name}</text>',
        ]
        for i, s in enumerate(subs):
            self.out.append(
                f'<text x="{x + 14}" y="{y + 57 + i * 15}" font-size="10.2" fill="{C_SUB}">{s}</text>'
            )

    def entity(self, x, y, w, h, title, subs=(), fill="#eef2ff", stroke="#b9c4ee"):
        self.box(x, y, w, h, title, subs, fill=fill, stroke=stroke, rx=2, tsize=13, ssize=10.2)

    def arrow(self, x1, y1, x2, y2, label=None, lx=None, ly=None, color="#7c8ba1", dashed=False):
        dash = ' stroke-dasharray="5 3"' if dashed else ""
        self.out.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" '
            f'stroke-width="1.6" marker-end="url(#arrow)"{dash}/>'
        )
        if label:
            self.out.append(
                f'<text x="{lx if lx is not None else (x1 + x2) / 2}" '
                f'y="{ly if ly is not None else (y1 + y2) / 2 - 5}" font-size="10.2" '
                f'fill="{C_MUTED}" text-anchor="middle">{label}</text>'
            )

    def path(self, pts, label=None, lx=None, ly=None, color="#7c8ba1", arrow=True):
        d = f"M {pts[0][0]} {pts[0][1]} " + " ".join(f"L {p[0]} {p[1]}" for p in pts[1:])
        marker = ' marker-end="url(#arrow)"' if arrow else ""
        self.out.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.6"{marker}/>')
        if label:
            self.out.append(
                f'<text x="{lx}" y="{ly}" font-size="10.2" fill="{C_MUTED}" '
                f'text-anchor="middle">{label}</text>'
            )

    def text(self, x, y, s, size=11, color=None, anchor="middle", weight="400"):
        self.out.append(
            f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
            f'fill="{color or C_MUTED}" text-anchor="{anchor}">{s}</text>'
        )

    def save(self, stem):
        self.out.append("</svg>")
        svg = "\n".join(self.out)
        os.makedirs(OUT_DIR, exist_ok=True)
        svg_path = os.path.join(OUT_DIR, f"{stem}.svg")
        html_path = os.path.join(OUT_DIR, f"{stem}.html")
        with open(svg_path, "w", encoding="utf-8") as f:
            f.write(svg)
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(
                '<!doctype html><html><head><meta charset="utf-8"><style>'
                f"html,body{{margin:0;padding:0;background:{BG};}}"
                f"</style></head><body>{svg}</body></html>"
            )
        print("written", svg_path)


def build_function_map():
    W, H = 1680, 880
    c = Canvas(
        W, H,
        "LexFin 金融制度知识问答系统 · 功能图",
        "功能域 6 个 · 功能点 34 个 · RBAC 三档（admin / editor / viewer）　·　2026-11-04"
        "　·　数据：16 文档 / 950 切片 / 1225 知识点",
    )

    c.band(96, 84, "①", "角色与权限", "#eaf1fe", "#b6caf3")
    for i, (t, s) in enumerate([
        ("管理员 admin", ["全部功能 · 用户与知识库管理"]),
        ("编辑者 editor", ["文档上传 / 解析 / 知识点导入"]),
        ("查看者 viewer", ["问答 · 检索 · 收藏（知识库只读）"]),
    ]):
        c.box(180 + i * 470, 112, 440, 56, t, s, fill="#f8fbff", stroke="#a9c4ee",
              tsize=13, ssize=10.2)

    c.band(196, 360, "②", "功能域与功能点", "#e6f0fd", "#aecdf0")
    domains = [
        ("智能问答", ["流式问答（SSE）", "引用卡片 · 条号页码", "多轮追问改写", "知识库范围筛选",
                  "检索模式 · Top-K", "answered / partial / refused"]),
        ("检索中心", ["混合检索 向量+BM25", "单通道切换", "Top-K 与分页", "分类 · 时效过滤",
                  "耗时与命中展示"]),
        ("文档管理", ["上传 PDF", "解析 · 重解析", "切片浏览", "原文下载",
                  "删除与状态", "分页 · 搜索"]),
        ("知识点库", ["列表搜索", "单条详情", "来源回定位", "覆盖率 · 校验状态",
                  "xlsx 批量导入", "发布 · 编辑"]),
        ("收藏与反馈", ["收藏消息", "收藏列表", "点赞 · 点踩", "会话历史"]),
        ("系统与运维", ["登录 · 注册", "JWT + RBAC", "健康检查 health", "一键启动 · 停止",
                    "60 题评测脚本", "pytest 156 项"]),
    ]
    for i, (name, feats) in enumerate(domains):
        x = 180 + i * 242
        c.box(x, 220, 228, 46, name, (), fill="#f7fbff", stroke="#aecdf0", tsize=13.5)
        for j, f in enumerate(feats):
            c.box(x, 276 + j * 44, 228, 36, f, (), fill="#ffffff", stroke="#d3e2f7",
                  tsize=10.8, ssize=9.5, bold=False, rx=7)

    # 权限矩阵
    c.band(572, 148, "③", "权限矩阵", "#e9f6ea", "#b5d9b7")
    cols = ["智能问答", "检索中心", "文档管理", "知识点库", "收藏反馈", "系统运维"]
    c.text(210, 640, "角色 \\ 功能域", 10.5, "#334155", anchor="start")
    for i, d in enumerate(cols):
        c.text(520 + i * 180, 640, d, 10.5, "#334155")
    for r, (role, marks) in enumerate([
        ("管理员", ["●", "●", "●", "●", "●", "●"]),
        ("编辑者", ["●", "●", "◐", "◐", "●", "○"]),
        ("查看者", ["●", "●", "○", "○", "●", "○"]),
    ]):
        y = 668 + r * 26
        c.text(210, y, role, 11, "#0f172a", anchor="start", weight="700")
        for i, m in enumerate(marks):
            color = "#15803d" if m == "●" else ("#b45309" if m == "◐" else "#94a3b8")
            c.text(520 + i * 180, y, m, 15, color)
    c.text(1478, 664, "● 全部　◐ 部分　○ 只读", 9.6, C_MUTED, anchor="start")

    c.band(740, 96, "④", "公共支撑", "#f2ecfd", "#cbb6ee")
    for i, (t, s) in enumerate([
        ("检索底座", ["BGE-large-zh 向量 + Milvus BM25", "RRF 融合 · 去重 · 线索加成"]),
        ("生成层", ["DeepSeek 流式 · [n] 角标校验", "answered / partial / refused 分级"]),
        ("数据与运维", ["MySQL · Milvus · MinIO · 6 容器", "start.ps1 一键启停 · 健康检查"]),
    ]):
        c.box(180 + i * 480, 756, 450, 62, t, s, fill="#fbf8ff", stroke="#cbb6ee",
              tsize=12.5, ssize=10)

    c.text(840, 864, "说明：功能点与前端路由、后端 API 一一对应；权限由 require_role 按层级判定（admin ⊃ editor ⊃ viewer）",
           10, C_MUTED)
    c.save("LexFin_功能图")


def build_data_flow():
    W, H = 1680, 1150
    c = Canvas(
        W, H,
        "LexFin 金融制度知识问答系统 · 数据流图（DFD）",
        "写入链路 + 查询链路 · 7 个处理过程（P）/ 5 个数据存储（D）/ 3 个外部实体"
        "　·　2175 = 950 切片 + 1225 知识点　·　2026-11-04",
    )

    # ① 写入链路
    c.band(96, 310, "①", "写入链路（知识入库）", "#fdf3e6", "#eec9a0")
    c.entity(180, 142, 360, 66, "管理员 / 编辑者", ["上传 PDF · 导入 xlsx"])
    c.process(200, 262, 250, 96, "P2", "上传与解析",
              ["POST /api/v1/documents", "pdfplumber · 80 字重叠切片"])
    c.process(510, 262, 250, 96, "P3", "切片与向量化",
              ["BGE-large-zh 1024 · CPU", "64 条/批 · 失败可重解析"])
    c.process(820, 262, 260, 96, "P4", "知识点导入",
              ["xlsx → 校验 → 引用回定位", "published + passed 双闸"])

    c.arrow(300, 208, 300, 260, "PDF + registry 元数据", lx=300, ly=240)
    c.path([(480, 208), (480, 234), (940, 234), (940, 260)], "知识点 xlsx", lx=730, ly=228)
    c.arrow(450, 310, 508, 310, "正文切片", lx=479, ly=302)

    # ② 数据存储
    c.band(426, 180, "②", "数据存储", "#e6f5f7", "#a5d2db")
    c.store(180, 470, 280, 112, "D1", "MySQL 8（:3307）",
            ["document / document_chunk", "knowledge_point · ft_kp ngram", "session / message / favorite"])
    c.store(480, 470, 280, 112, "D2", "Milvus 向量（:19530）",
            ["finrag_embedding_v1 · 2175 行", "950 切片 + 1225 知识点", "dim 1024 · COSINE"])
    c.store(780, 470, 280, 112, "D3", "Milvus BM25（:19530）",
            ["finrag_bm25_v1 · 2175 行", "jieba 分析器 · 稀疏倒排", "与向量库双写"])
    c.store(1080, 470, 260, 112, "D4", "MinIO 对象存储",
            ["原始 PDF · ← P2 写入", "15 份制度原文", "下载 / 预览链接"])
    c.store(1360, 470, 260, 112, "D5", "模型缓存 data/models",
            ["BGE / bge-reranker 权重", "离线下载 · 只读", "HF_HUB_OFFLINE=1"])

    c.arrow(280, 358, 280, 468, "document / chunk 行", lx=280, ly=432)
    c.arrow(600, 358, 600, 468, "950 条向量", lx=600, ly=432)
    c.arrow(730, 358, 840, 468, "切片文本 → BM25", lx=884, ly=428)
    c.arrow(1000, 358, 1000, 468, "知识点文本 → BM25", lx=1000, ly=432)
    c.path([(900, 358), (900, 396), (330, 396), (330, 468)],
           "1225 知识点行", lx=600, ly=390)

    # ③ 查询链路
    c.band(626, 324, "③", "查询链路（在线问答 · SSE）", "#e6f0fd", "#aecdf0")
    c.entity(180, 662, 200, 84, "用户 / 浏览器", ["JWT 登录态 · SSE 客户端"])
    c.process(420, 662, 200, 84, "P1", "认证与权限", ["JWT 解析 · RBAC 三档"])
    c.process(660, 662, 210, 84, "P5", "查询理解与扩展", ["analyze · LLM 改写 2~3 条"])
    c.process(910, 662, 220, 84, "P6", "混合检索与融合", ["向量‖BM25 · RRF · 去重"])
    c.process(1170, 662, 200, 84, "P7", "生成与引用校验", ["Top-5 · [n] 校验 · 分级"])
    c.entity(1400, 662, 220, 84, "DeepSeek chat", ["外部 LLM API"])

    c.arrow(380, 704, 418, 704, "问题", lx=399, ly=696)
    c.arrow(620, 704, 658, 704)
    c.arrow(870, 704, 908, 704, "检索式", lx=889, ly=696)
    c.arrow(1130, 704, 1168, 704, "Top-5 条文", lx=1149, ly=696)
    c.arrow(1370, 690, 1398, 690, "提示词", lx=1384, ly=682)
    c.arrow(1398, 722, 1372, 722, "流式 token", lx=1385, ly=738, dashed=True)

    c.arrow(440, 582, 440, 660, "users / 角色", lx=440, ly=624)
    c.arrow(920, 582, 920, 660, "向量 Top20 ‖ BM25 Top20", lx=1035, ly=624)

    c.path([(1270, 746), (1270, 878), (280, 878), (280, 748)],
           "答案 + 角标 + 引用卡片（answered / partial / refused）", lx=780, ly=870)

    # ④ 不变量
    c.band(970, 150, "④", "关键不变量（数据契约）", "#f0f1f5", "#c9cad4")
    for i, (t, s) in enumerate([
        ("入库双闸", ["published + passed 才可召回", "SQL 与检索层双重过滤"]),
        ("索引一致", ["2175 = 950 切片 + 1225 知识点", "向量库与 BM25 行数对齐"]),
        ("引用可回溯", ["知识点 → 条号 + 页码", "四路回定位不唯一即报错"]),
        ("回答可验证", ["答案必须带 [n] 角标", "无引用 → refused；有引用无结论 → partial"]),
    ]):
        c.box(180 + i * 360, 1016, 340, 64, t, s, fill="#f9fafc", stroke="#c9cad4",
              tsize=12.5, ssize=9.8)

    c.save("LexFin_数据流图")


if __name__ == "__main__":
    build_function_map()
    build_data_flow()
    print("\n渲染 PNG：")
    for name, h in (("LexFin_功能图", 880), ("LexFin_数据流图", 1150)):
        print(
            f'  "/c/Program Files/Google/Chrome/Application/chrome.exe" --headless=new '
            f'--disable-gpu --hide-scrollbars --force-device-scale-factor=2 '
            f'--window-size=1680,{h} --virtual-time-budget=3000 '
            f'--screenshot="{OUT_DIR}/{name}.png" "{OUT_DIR}/{name}.html"'
        )
