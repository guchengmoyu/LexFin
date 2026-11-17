"""生成《LexFin 问答质量巡检报告》Markdown + Word 两个版本。

数据来源：生产库 finrag 的 qa_message / qa_citation 表导出文件（.tmp_qa/all.tsv），
由以下命令生成：

    docker exec -i finrag-mysql mysql -uroot -p*** --default-character-set=utf8mb4 finrag -N -e "
      SELECT m.id, DATE_FORMAT(m.created_at,'%Y-%m-%d %H:%i'), m.answer_type,
             ROUND(m.confidence,3),
             (SELECT COUNT(*) FROM qa_citation c WHERE c.message_id=m.id),
             m.latency_ms, m.retrieval_mode, m.model_name,
             REPLACE(COALESCE(q.content,'(未记录)'),'\n',' '), m.session_id
      FROM qa_message m
      LEFT JOIN qa_message q ON q.session_id=m.session_id
           AND q.id=(SELECT MAX(id) FROM qa_message WHERE session_id=m.session_id AND role='user' AND id<m.id)
      WHERE m.role='assistant' ORDER BY m.id;" > .tmp_qa/all.tsv

用法：
    backend/.venv/Scripts/python.exe scripts/build_qa_quality_report.py
"""

from __future__ import annotations

import io
import os
from collections import Counter, defaultdict
from datetime import date

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TSV = os.path.join(ROOT, ".tmp_qa", "all.tsv")
OUT_DIR = os.path.join(ROOT, "reports")
OUT_MD = os.path.join(OUT_DIR, "LexFin_问答质量巡检报告_2026-11-08.md")
OUT_DOCX = os.path.join(OUT_DIR, "LexFin_问答质量巡检报告_2026-11-08.docx")

TODAY = "2026-11-08"

# 问题 -> (归类, 说明, 建议补入的制度)
QUESTION_META = [
    ("证券的定义是什么", "半缺语料",
     "《证券法》第二条只规定适用范围（股票、公司债券、存托凭证…适用本法），全库没有「证券是指…」的定义条款",
     "《证券法》第一条、第二条释义"),
    ("营业执照", "真缺语料",
     "命中的是证券、保险领域的「擅自设立 / 非法经营」条款，缺市场主体登记的一般性禁止与处罚规定",
     "《市场主体登记管理条例》《无证无照经营查处办法》"),
    ("开公司没拿到执照", "真缺语料",
     "同属市场主体登记范畴，库内只有证券、保险、证券登记结算的特定违法情形",
     "《市场主体登记管理条例》"),
    ("基金和股票", "真缺语料",
     "只有「证券投资基金份额上市交易适用《证券法》」一句，缺基金与股票在性质、权利义务、风险上的区分条款",
     "《证券投资基金法》"),
    ("银行本钱不够", "标签误伤",
     "正文以「结论：…[1]」开头、含分点与 [5] 角标，结论明确，仅补充说明里的局部否定触发了拒答词表",
     "无需补料，修判定即可"),
    ("流动性覆盖率", "标签误伤",
     "正文已给出「流动性覆盖率的最低监管标准为不低于 100% [1]」，0.955 置信度、3 条引用",
     "无需补料，修判定即可"),
]


def meta_for(question: str):
    for key, cat, note, doc in QUESTION_META:
        if key in question:
            return cat, note, doc
    return "待分类", "", ""


def load_rows():
    rows = []
    with io.open(TSV, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line.strip():
                continue
            parts = line.split("\t")
            while len(parts) < 10:
                parts.append("")
            rows.append({
                "id": int(parts[0]),
                "ts": parts[1],
                "type": parts[2],
                "conf": float(parts[3]) if parts[3] else 0.0,
                "cites": int(parts[4]) if parts[4] else 0,
                "latency": int(parts[5]) if parts[5] else 0,
                "mode": parts[6],
                "model": parts[7],
                "question": parts[8].strip(),
                "session": parts[9],
            })
    return rows


def secs(ms: int) -> str:
    return f"{ms / 1000:.1f}s"


def build_blocks(rows):
    total = len(rows)
    by_type = Counter(r["type"] for r in rows)
    avg_lat = {t: sum(r["latency"] for r in rows if r["type"] == t) / max(1, by_type[t])
               for t in ("answered", "partial", "refused")}
    avg_conf = {t: sum(r["conf"] for r in rows if r["type"] == t) / max(1, by_type[t])
                for t in ("answered", "partial")}
    sessions = len({r["session"] for r in rows})
    first = min(r["ts"] for r in rows)
    last = max(r["ts"] for r in rows)

    bad = [r for r in rows if r["type"] in ("refused", "partial")]
    groups = defaultdict(list)
    for r in bad:
        groups[(r["question"], r["type"])].append(r)
    # refused 在前，按次数降序；partial 按次数降序
    ordered = sorted(groups.items(),
                     key=lambda kv: (kv[0][1] != "refused",
                                     min(i["ts"] for i in kv[1]) if kv[0][1] == "refused" else -len(kv[1]),
                                     kv[0][0]))

    partial_ok = sum(len(v) for (q, t), v in groups.items() if t == "partial" and meta_for(q)[0] == "真缺语料")
    partial_half = sum(len(v) for (q, t), v in groups.items() if t == "partial" and meta_for(q)[0] == "半缺语料")
    partial_mis = sum(len(v) for (q, t), v in groups.items() if t == "partial" and meta_for(q)[0] == "标签误伤")
    refused_n = by_type["refused"]
    partial_n = by_type["partial"]

    b = []
    b.append(("title", "LexFin 问答质量巡检报告"))
    b.append(("subtitle",
              f"拒答与「证据不充分」专项 · 数据源 finrag.qa_message（{total} 条回答 / {sessions} 个会话） · {TODAY}"))

    b.append(("h1", "一、结论摘要"))
    b.append(("p", f"本次巡检直接读取生产库 finrag 的 qa_message 与 qa_citation 表，覆盖 {first[:10]} 至 {last[:10]} "
                   f"期间的全部 {total} 条回答、{sessions} 个会话。结论如下："))
    b.append(("bullets", [
        f"正常回答 {by_type['answered']} 条（{by_type['answered'] / total:.1%}），"
        f"「证据不充分」{partial_n} 条（{partial_n / total:.1%}），完全拒答 {refused_n} 条（{refused_n / total:.1%}）。",
        "6 条拒答全部发生在 11-03 01:20 之前的旧版本，只涉及 2 个问题；口语化检索改造上线后，"
        "同样的问题重新提问均返回「证据不充分 + 引用」，不再空口拒答。",
        f"「证据不充分」的 {partial_n} 条里，{partial_ok} 条确属语料缺口（4 个问题），"
        f"{partial_half} 条属半缺语料（证券的定义），{partial_mis} 条是判定逻辑误伤"
        "（2 个问题，正文结论明确、置信度 0.71~0.96）。",
        "因此当前的主要矛盾不是「检索不到」，而是两点：一是语料边界没有覆盖市场主体登记、证券定义、"
        "基金与股票这三类问题；二是拒答判定把「补充说明里的局部否定」当成了整体拒答。",
    ]))
    b.append(("table",
              ["判定类型", "数量", "占比", "平均耗时", "平均置信度"],
              [["answered 正常回答", str(by_type["answered"]), f"{by_type['answered'] / total:.1%}",
                secs(avg_lat["answered"]), f"{avg_conf['answered']:.3f}"],
               ["partial 证据不充分", str(partial_n), f"{partial_n / total:.1%}",
                secs(avg_lat["partial"]), f"{avg_conf['partial']:.3f}"],
               ["refused 完全拒答", str(refused_n), f"{refused_n / total:.1%}",
                secs(avg_lat["refused"]), "—"],
               ["合计", str(total), "100.0%", "—", "—"]],
              [4.2, 2.2, 2.2, 2.6, 3.2]))

    b.append(("h1", "二、数据口径"))
    b.append(("p", f"统计对象为 role=assistant 的消息（{total} 条），提问取同会话中该回答之前最近的一条 user 消息；"
                   f"时间口径为 created_at，跨 {sessions} 个会话。模型统一为 deepseek-chat，检索模式为 hybrid"
                   "（BGE 向量 + Milvus BM25 双通道，RRF 融合）。"))
    b.append(("p", "判定口径：answered = 正文带 [n] 角标且引用校验通过；partial = 有可用引用但模型未给出直接结论；"
                   "refused = 无可用引用，或正文命中拒答措辞后被模板覆盖。"))
    b.append(("p", "注意：表中的耗时包含 DeepSeek 流式生成与容器冷启动，不等于检索耗时（检索本身实测 0.7~0.8 秒）；"
                   "同一问题在不同时间提问耗时差异大，主要来自首字延迟波动。"))

    # 三、refused
    b.append(("h1", "三、完全未回答的问题（refused，6 条）"))
    ref_rows = []
    for (q, t), items in ordered:
        if t != "refused":
            continue
        ref_rows.append([q, str(len(items)), min(i["ts"] for i in items), "0.000", "0",
                         secs(sum(i["latency"] for i in items) / len(items))])
    b.append(("table", ["问题", "次数", "首次出现", "置信度", "引用数", "平均耗时"], ref_rows,
              [6.2, 1.4, 3.2, 1.8, 1.6, 2.0]))
    b.append(("h2", "3.1 现象"))
    b.append(("p", "返回内容是统一模板：「根据现有知识库，暂未检索到与『…』直接相关的制度规定。建议您可以："
                   "1. 换用制度原文中的表述重新提问…」，前端显示「可信度低 0 分 · 知识库未命中，已拒答」，"
                   "两条引用为空。"))
    b.append(("h2", "3.2 根因（11-03 已修复）"))
    b.append(("bullets", [
        "关键词通道被泛词带偏：关键词检索走 MySQL ngram 全文索引且是 OR 语义，「定义 / 没有 / 继续」这类"
        "稀有泛词的 IDF 远高于领域词，直接压过「证券 / 营业执照」，返回的是《商业银行资本管理办法》第一百八十一条的百分比表格切片。",
        "模型不肯下结论：检索给到的其实已经是《证券法》第一百零八条、第一百二十条、《保险法》第一百六十一条等邻近条文，"
        "模型自己判断「答非所问」，于是在正文里写了拒答。",
        "后置判定把它固化成模板：正文没有 [n] 角标即判 refused，并用模板覆盖模型输出，正常的解释性文字全部丢失。",
    ]))
    b.append(("h2", "3.3 修复效果"))
    b.append(("table", ["问题", "修复前", "修复后"],
              [["证券的定义是什么？", "refused，0 分，0 引用",
                "partial，0.704~0.840，3 条引用（《证券法》第二条等）"],
               ["如果我没有获得营业执照，还能继续营业嘛", "refused，0 分，0 引用",
                "partial，0.864~0.911，3 条引用（《保险法》第一百六十一条等）"]],
              [5.8, 4.6, 6.2]))
    b.append(("p", "修复手段是三层：检索式扩展（LLM 把口语问题改写成 2~3 条制度原文式检索式，多路融合）、"
                   "关键词通道换成 Milvus 2.5 原生 BM25（jieba 分词、去掉 OR 语义噪声）、"
                   "证据不足但确有相关条文时改判 partial 并附 Top-3 依据清单。"))

    # 四、partial
    b.append(("h1", "四、证据不充分的问题（partial，18 条）"))
    p_rows = []
    for (q, t), items in ordered:
        if t != "partial":
            continue
        cat = meta_for(q)[0]
        confs = [i["conf"] for i in items]
        p_rows.append([q, str(len(items)),
                       f"{min(confs):.3f}" if min(confs) == max(confs) else f"{min(confs):.3f}~{max(confs):.3f}",
                       secs(sum(i["latency"] for i in items) / len(items)), cat])
    p_rows.append(["合计", str(partial_n), "—", secs(avg_lat["partial"]), "—"])
    b.append(("table", ["问题", "次数", "置信度", "平均耗时", "归类"], p_rows,
              [6.4, 1.4, 3.0, 2.2, 2.6]))

    b.append(("h2", "4.1 真缺语料（4 个问法、8 条）"))
    b.append(("p", "这四类问题的共同点是：检索确实命中了条文，但命中的是相邻领域的规定，制度库里没有能直接回答的条款。"
                   "模型的处理是对的——它说明缺什么，而不是硬编一个结论。"))
    b.append(("bullets", [
        "营业执照 / 无照经营（2 条 partial + 3 条历史拒答）：命中的是《保险法》第一百六十一条「非法经营商业保险业务」、"
        "《证券法》第一百八十条「擅自设立证券公司」这类特定情形，缺市场主体登记的一般性禁止与处罚规定。",
        "基金和股票有什么区别（2 条，两种标点写法各一次）：只有《证券法》第二条「证券投资基金份额的上市交易，适用本法」，"
        "没有基金与股票在性质、权利义务、风险特征上的区分条款。",
        "开公司没拿到执照还能做生意吗（4 条）：同属市场主体登记范畴，库内只有证券、保险、证券登记结算的特定违法情形。",
    ]))
    b.append(("h2", "4.2 半缺语料：证券的定义（5 条）"))
    b.append(("quote",
              "根据现有知识库，暂未检索到相关规定。缺少的信息说明：现有参考条文仅规定了《证券法》的适用范围"
              "（股票、公司债券、存托凭证和国务院依法认定的其他证券的发行和交易适用本法）[1]，以及证券交易、"
              "上市交易、收购要约等相关条款……若需回答证券的定义，需《中华人民共和国证券法》中的证券定义条款，"
              "现有库中未覆盖该内容。"))
    b.append(("p", "这是 partial 设计想要的效果：不硬答，但把「为什么答不了、缺哪一条」讲清楚，并给出可核查的邻近条文。"))

    b.append(("h2", "4.3 标签误伤（2 个问题，5 条）"))
    b.append(("quote",
              "流动性覆盖率的最低监管标准为不低于 100% [1]。……补充说明：参考资料未提供第六十条第二款的具体内容，"
              "该条款所指的具体范围不属于现有知识库范围，现有知识库中未检索到相关规定。"))
    b.append(("p", "前半段是一份完整、可用的答案（置信度 0.955、3 条引用），后半段只是对某一个子条款的补充说明，"
                   "却让整条回答被判成「证据不足以直接作答」。id=81、75、71、67「银行本钱不够会怎么样」是同一形态："
                   "正文以「结论：…[1]」开头，含分点与 [5] 角标，结论清晰。"))
    b.append(("p", "对比更能说明问题：同一个「流动性覆盖率的监管标准是什么？」在 10-28（id=28）判为 answered、置信度 0.672，"
                   "在 11-03（id=85）置信度升到 0.955 却判为 partial——判定与质量无关节，只与措辞有关。"))

    # 五、判定逻辑
    b.append(("h1", "五、判定逻辑的问题与修复建议"))
    b.append(("p", "判定位置在 backend/app/services/qa.py 的后置分支：citations_used 为空、或 "
                   "_is_refusal_text(answer_text) 命中，即置 answer_type=refused 并用模板覆盖原文；"
                   "有引用但正文没有角标则置 partial。拒答词表为：暂未检索到 / 未检索到相关规定 / 无法回答 / "
                   "根据现有知识库，暂未检索到。"))
    b.append(("bullets", [
        "问题一：匹配范围是全文。模型在「补充说明」里写「现有知识库中未检索到相关规定」属于局部否定，"
        "与「整体无法回答」不是一回事。",
        "问题二：置信度不参与判定。0.955 分与 0 分走同一条规则，导致高质量回答被降级。",
        "建议 A（最小改动，推荐先做）：只匹配正文前 80 个字符，并要求出现「无法回答 / 不能回答 / 未检索到相关规定」"
        "这类整体性措辞才判 refused；补充说明里的「未检索到某条款」不再触发。",
        "建议 B（更彻底）：citations_used 非空即不判 refused，最多判 partial；把「超出知识库范围」单独做成 "
        "out_of_scope 类型，前端文案区分「没找到」与「找到了但答不了」。",
        "预期收益：修复后 5 条 partial 会变成 answered，partial 占比从 50.0% 降到 36.1%，"
        "「证据不足」标签重新变得可信。",
    ]))

    # 六、语料缺口
    b.append(("h1", "六、语料缺口清单"))
    gap_rows = []
    for key, cat, note, doc in QUESTION_META:
        related = [q for (q, t) in groups if key in q]
        if not related:
            continue
        cnt = sum(len(groups[(q, t)]) for (q, t) in groups if key in q)
        prio = "P0" if "市场主体登记" in doc else ("P2" if cat == "标签误伤" else "P1")
        gap_rows.append([key, f"{cnt} 条", doc, prio])
    b.append(("table", ["缺口", "涉及条数（含拒答）", "建议补入 / 处理", "优先级"], gap_rows,
              [5.2, 2.8, 6.4, 2.2]))
    b.append(("p", "目前制度库是 15 份（银行 5、证券 5、保险 5）、950 个切片、1225 条知识点。"
                   "补 3 份制度即可覆盖上述 4 个真缺语料的问题；按现有入库脚本（registry → 解析 → 双写索引）"
                   "约 1 小时可完成入库与重跑评测。"))

    # 七、改进与验收
    b.append(("h1", "七、改进与验收"))
    b.append(("bullets", [
        "P0 修拒答判定（0.5 天）：按建议 A 落地，补 3 条单测（整体拒答 / 局部否定 / 有引用但无角标），"
        "然后重跑这 8 个问题确认标签正确。",
        "P0 补 3 份制度（0.5 天）：《市场主体登记管理条例》《证券投资基金法》《证券法》释义，"
        "入库后重跑 60 题评测，确认检索指标不回归。",
        "P1 增加 out_of_scope 类型（1 天）：前端三色标签（已回答 / 证据不足 / 超出知识库范围）。",
        "P1 答案侧评测（1~2 天）：抽检 20 条，faithfulness ≥ 0.9、引用条号正确率 ≥ 90%、拒答正确率 ≥ 90%。",
    ]))
    b.append(("table", ["验收项", "当前值", "目标值", "验证方式"],
              [["60 题 hit@1（口语集）", "0.833", "≥ 0.833（不回归）", "scripts/eval_retrieval.py"],
               ["partial 误判条数", "5", "0", "本报告重跑"],
               ["真缺语料问题占比", "4 / 8 个问题", "≤ 1 个", "补料后重跑 8 问"],
               ["答案侧 faithfulness", "未评测", "≥ 0.9", "20 条人工抽检"]],
              [5.6, 3.6, 3.6, 3.8]))

    # 附录 A
    b.append(("h1", "附录 A　全量回答清单"))
    rows_a = []
    for r in rows:
        q = r["question"] if len(r["question"]) <= 22 else r["question"][:22] + "…"
        rows_a.append([str(r["id"]), r["ts"][5:], r["type"], f"{r['conf']:.3f}", str(r["cites"]),
                       secs(r["latency"]), q])
    b.append(("table", ["id", "时间", "类型", "置信度", "引用", "耗时", "提问"], rows_a,
              [1.0, 2.2, 1.9, 1.4, 1.1, 1.5, 7.5], 8))

    # 附录 B
    b.append(("h1", "附录 B　复现方式"))
    b.append(("p", "以下 SQL 可复现本报告的全部统计（在 finrag-mysql 容器内执行）："))
    b.append(("code",
              "SELECT m.answer_type, COUNT(*) AS n, ROUND(AVG(m.latency_ms)) AS avg_ms,\n"
              "       ROUND(AVG(m.confidence),3) AS avg_conf\n"
              "FROM qa_message m WHERE m.role='assistant' GROUP BY m.answer_type;\n\n"
              "SELECT m.id, m.answer_type, ROUND(m.confidence,3) AS conf,\n"
              "       (SELECT COUNT(*) FROM qa_citation c WHERE c.message_id=m.id) AS cites,\n"
              "       m.latency_ms, q.content AS question, m.created_at\n"
              "FROM qa_message m\n"
              "LEFT JOIN qa_message q ON q.session_id=m.session_id\n"
              "     AND q.id=(SELECT MAX(id) FROM qa_message\n"
              "               WHERE session_id=m.session_id AND role='user' AND id<m.id)\n"
              "WHERE m.role='assistant' AND m.answer_type IN ('refused','partial')\n"
              "ORDER BY m.created_at;"))
    b.append(("p", "生成脚本：scripts/build_qa_quality_report.py（本文件）。"
                   "重新导出 .tmp_qa/all.tsv 后执行即可再生成一版。"))

    # 附录 C
    b.append(("h1", "附录 C　字段说明"))
    b.append(("table", ["字段", "含义"],
              [["qa_message.content", "回答正文（含 [n] 角标与依据清单）"],
               ["qa_message.answer_type", "answered / partial / refused / error / clarify"],
               ["qa_message.confidence", "可信度 0~1，由向量相似度、关键词覆盖、引用覆盖等加权"],
               ["qa_message.latency_ms", "端到端耗时（含 LLM 流式生成）"],
               ["qa_message.retrieval_mode", "hybrid / vector / keyword，本次全部为 hybrid"],
               ["qa_citation", "回答引用的条文快照（文档、条号、页码、片段）"]],
              [5.2, 11.4]))
    return b


# --------------------------------------------------------------------------
# Markdown 渲染
# --------------------------------------------------------------------------
def render_md(blocks) -> str:
    out = []
    for blk in blocks:
        kind = blk[0]
        if kind == "title":
            out.append(f"# {blk[1]}\n")
        elif kind == "subtitle":
            out.append(f"*{blk[1]}*\n")
        elif kind == "h1":
            out.append(f"\n## {blk[1]}\n")
        elif kind == "h2":
            out.append(f"\n### {blk[1]}\n")
        elif kind == "p":
            out.append(f"{blk[1]}\n")
        elif kind == "quote":
            out.append("\n".join("> " + line for line in blk[1].split("\n")) + "\n")
        elif kind == "bullets":
            out.append("\n".join(f"- {item}" for item in blk[1]) + "\n")
        elif kind == "code":
            out.append("```sql\n" + blk[1] + "\n```\n")
        elif kind == "table":
            headers, rows = blk[1], blk[2]
            out.append("| " + " | ".join(headers) + " |")
            out.append("|" + "|".join([" --- "] * len(headers)) + "|")
            for row in rows:
                out.append("| " + " | ".join(str(c).replace("|", "\\|") for c in row) + " |")
            out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------------
# Word 渲染
# --------------------------------------------------------------------------
NAVY = RGBColor(0x1B, 0x33, 0x55)
BLUE = RGBColor(0x2E, 0x5C, 0x8A)
GREY = RGBColor(0x66, 0x70, 0x7C)


def set_font(run, name="宋体", size=None, bold=None, color=None):
    run.font.name = name
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), name)
    rfonts.set(qn("w:ascii"), name)
    rfonts.set(qn("w:hAnsi"), name)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color


def shade(cell, hex_fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    tc_pr.append(shd)


def table_borders(table, color="C9D6E3", size="6"):
    tbl = table._tbl
    tbl_pr = tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), size)
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), color)
        borders.append(el)
    tbl_pr.append(borders)


def add_page_footer(section, text):
    footer = section.footer
    para = footer.paragraphs[0]
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = para.add_run(text + "    ")
    set_font(run, "宋体", 8, False, GREY)
    run = para.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = "PAGE"
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_end)
    set_font(run, "宋体", 8, False, GREY)


def render_docx(blocks, path):
    doc = Document()
    section = doc.sections[0]
    section.page_height = Cm(29.7)
    section.page_width = Cm(21.0)
    section.top_margin = Cm(2.2)
    section.bottom_margin = Cm(2.0)
    section.left_margin = Cm(2.2)
    section.right_margin = Cm(2.2)
    add_page_footer(section, "LexFin 金融制度知识问答系统 · 问答质量巡检报告")

    normal = doc.styles["Normal"]
    normal.font.name = "宋体"
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    normal.paragraph_format.line_spacing = 1.45
    normal.paragraph_format.space_after = Pt(4)

    for blk in blocks:
        kind = blk[0]
        if kind == "title":
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(2)
            set_font(p.add_run(blk[1]), "微软雅黑", 20, True, NAVY)
        elif kind == "subtitle":
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_after = Pt(14)
            set_font(p.add_run(blk[1]), "微软雅黑", 9, False, GREY)
        elif kind == "h1":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(16)
            p.paragraph_format.space_after = Pt(6)
            p.paragraph_format.keep_with_next = True
            set_font(p.add_run(blk[1]), "微软雅黑", 14, True, NAVY)
            pPr = p._p.get_or_add_pPr()
            pbdr = OxmlElement("w:pBdr")
            bottom = OxmlElement("w:bottom")
            bottom.set(qn("w:val"), "single")
            bottom.set(qn("w:sz"), "8")
            bottom.set(qn("w:space"), "3")
            bottom.set(qn("w:color"), "1B3355")
            pbdr.append(bottom)
            pPr.append(pbdr)
        elif kind == "h2":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(4)
            p.paragraph_format.keep_with_next = True
            set_font(p.add_run(blk[1]), "微软雅黑", 11.5, True, BLUE)
        elif kind == "p":
            p = doc.add_paragraph()
            p.paragraph_format.first_line_indent = Cm(0.0)
            set_font(p.add_run(blk[1]), "宋体", 10.5)
        elif kind == "quote":
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.8)
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(8)
            pPr = p._p.get_or_add_pPr()
            pbdr = OxmlElement("w:pBdr")
            left = OxmlElement("w:left")
            left.set(qn("w:val"), "single")
            left.set(qn("w:sz"), "18")
            left.set(qn("w:space"), "8")
            left.set(qn("w:color"), "9DB4CC")
            pbdr.append(left)
            pPr.append(pbdr)
            shd = OxmlElement("w:shd")
            shd.set(qn("w:val"), "clear")
            shd.set(qn("w:color"), "auto")
            shd.set(qn("w:fill"), "F4F7FB")
            pPr.append(shd)
            set_font(p.add_run(blk[1]), "宋体", 9.5, False, RGBColor(0x33, 0x3B, 0x45))
        elif kind == "bullets":
            for item in blk[1]:
                p = doc.add_paragraph(style="List Bullet")
                p.paragraph_format.left_indent = Cm(0.75)
                p.paragraph_format.space_after = Pt(3)
                set_font(p.add_run(item), "宋体", 10.5)
        elif kind == "code":
            for line in blk[1].split("\n"):
                p = doc.add_paragraph()
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.line_spacing = 1.15
                pPr = p._p.get_or_add_pPr()
                shd = OxmlElement("w:shd")
                shd.set(qn("w:val"), "clear")
                shd.set(qn("w:color"), "auto")
                shd.set(qn("w:fill"), "F2F4F7")
                pPr.append(shd)
                set_font(p.add_run(line if line else " "), "Consolas", 8.5,
                         False, RGBColor(0x24, 0x2B, 0x33))
            doc.add_paragraph().paragraph_format.space_after = Pt(2)
        elif kind == "table":
            headers, rows = blk[1], blk[2]
            widths = blk[3] if len(blk) > 3 else None
            size = blk[4] if len(blk) > 4 else 9
            table = doc.add_table(rows=1, cols=len(headers))
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            table.autofit = False
            table_borders(table)
            hdr = table.rows[0].cells
            for i, h in enumerate(headers):
                hdr[i].text = ""
                para = hdr[i].paragraphs[0]
                para.alignment = WD_ALIGN_PARAGRAPH.CENTER
                set_font(para.add_run(h), "微软雅黑", size, True, NAVY)
                shade(hdr[i], "E8EFF7")
            for row in rows:
                cells = table.add_row().cells
                for i, val in enumerate(row):
                    cells[i].text = ""
                    para = cells[i].paragraphs[0]
                    if i > 0 and len(str(val)) <= 12:
                        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    set_font(para.add_run(str(val)), "宋体", size)
            if widths:
                for r in table.rows:
                    for i, w in enumerate(widths):
                        r.cells[i].width = Cm(w)
            doc.add_paragraph().paragraph_format.space_after = Pt(4)

    doc.core_properties.title = "LexFin 问答质量巡检报告"
    doc.core_properties.subject = "拒答与证据不充分专项"
    doc.core_properties.author = "LexFin 项目组"
    doc.save(path)


def main():
    rows = load_rows()
    blocks = build_blocks(rows)
    os.makedirs(OUT_DIR, exist_ok=True)
    md = render_md(blocks)
    with io.open(OUT_MD, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(md)
    render_docx(blocks, OUT_DOCX)
    print(f"rows={len(rows)} md={os.path.getsize(OUT_MD)}B docx={os.path.getsize(OUT_DOCX)}B")
    print(OUT_MD)
    print(OUT_DOCX)


if __name__ == "__main__":
    main()
