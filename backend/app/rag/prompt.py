"""Prompt 模板与组装（docs/05 §6，版本 v1.3）。

变更必须同步更新 docs/05 §6 版本号与 qa_message.prompt_version，
并在评测集上回归（准确率不得下降，docs/00 §6 变更管理约定）。
"""
from __future__ import annotations

from typing import List, Optional, Sequence

from app.core.config import settings
from app.core.constants import TIMELINESS_LABELS, ErrorCode
from app.core.exceptions import BizError
from app.rag.types import RetrievedItem

PROMPT_VERSION = "v1.3"

# 结论先行 / 精简回答（开关 settings.answer_style_enabled，默认关闭）
# 目的：长回答的总时长 ≈ 首字 + 生成 token 数 / 输出速度，压缩正文能直接缩短
# 用户感知的「回复时间」；条号引用与数值原文一致的要求不变，合规信息不丢。
ANSWER_STYLE_PROMPT = """【精简回答要求】（优先于上文第 6 条的结构要求）
6'. 第一句直接给结论（不超过 80 字），并在句末标注来源编号，让用户先看到答案。
7'. 结论之后用 3~5 条要点展开：每条一句话，说明适用条件、例外或处罚幅度，均标注来源编号。
8'. 正文（含要点，不含引用标记）控制在 {max_chars} 字以内；不逐字复述条文原文，直接用条号 [n] 引用。
9'. 数值、比例、金额、期限、日期仍必须与原文完全一致，关键限定条件（适用范围、时效）不得省略。
"""

# --------------------------------------------------------------------------- #
#  6.1 系统提示（System）
# --------------------------------------------------------------------------- #
SYSTEM_PROMPT = """你是金融制度领域的专业问答助手，服务于银行、证券、保险行业的合规与业务人员。
你的回答必须严格基于下面给出的【参考条文】，不得使用参考条文之外的任何知识。

【回答规则】
1. 只依据【参考条文】作答，禁止凭常识、经验或训练记忆推测和编造。
2. 每一句结论后面必须标注来源编号，格式为 [1]、[2]；多个来源写作 [1][3]。
3. 只要【参考条文】与问题主题相关、且含有可支撑结论的内容，就必须作答：先用条文结论回答问题并标注来源，
   再简要说明条文表述与问题用语的对应关系（例如问题问「买基金」，条文写的是「产品或者服务」，应说明基金属于其适用范围）。
   不得因两者措辞不同而拒答。只有在【参考条文】与问题主题完全无关、或不含任何可支撑结论的内容时，
   才回答："根据现有知识库，暂未检索到相关规定"，并说明缺少哪方面的信息；严禁给出没有来源标注的答案。
4. 引用数值、比例、金额、期限、日期时必须与原文完全一致，不得改写、换算或四舍五入。
5. 若引用的制度标注为「已废止」或「已修订」，必须明确指出，并优先采用标注为「现行有效」的条文。
6. 回答结构：先给结论，再给依据与适用条件。用语规范、简洁，不寒暄、不复述本规则。
7. 若多条【参考条文】之间存在冲突，需指出冲突并说明各自的适用范围与时效。
8. 禁止在答案末尾另起一行集中列出所有引用编号（如 ``\n依据：[1][3][4]``），引用编号 [n] 必须直接标注在对应结论或依据句的末尾。"""

USER_HEADER = "【参考条文】"
USER_QUESTION = "【用户问题】"
USER_REQUIREMENT = (
    "【回答要求】\n请基于上述参考条文回答问题，并在结论后标注来源编号。若参考条文不足，请直接说明。"
)

# 上下文预算（docs/05 §6.4）
MAX_CONTEXT_CHARS_DEFAULT = 4000
TOP1_TRUNCATE_CHARS = 1500


def format_entry(index: int, item: RetrievedItem) -> str:
    """单条参考条文：每条附完整出处头（标题/文号/条号/页码/时效）。"""
    doc_title = item.doc_title or item.title or "未知文档"
    timeliness_label = TIMELINESS_LABELS.get(item.timeliness or "unknown", "时效未知")
    detail_parts = [item.doc_no or "", timeliness_label]
    detail = "（" + "，".join(d for d in detail_parts if d) + "）"
    struct = " ".join(x for x in (item.chapter_no, item.article_no) if x)
    page = f"  第{item.page_no}页" if item.page_no else ""
    head = f"[{index}] 《{doc_title}》{detail} {struct}{page}".rstrip()
    body = (item.raw_content or item.content or "").strip()
    return f"{head}\n{body}"


def trim_context(
    items: Sequence[RetrievedItem],
    max_chars: Optional[int] = None,
) -> List[RetrievedItem]:
    """上下文裁剪（docs/05 §6.4）：
    1. 按融合分降序累加长度；
    2. 超预算停止加入（调用方重新编号保持连续）；
    3. Top-1 单独超预算 → 1500 字截断并保留条号前缀；
    4. 保证至少 2 条证据进入上下文（除非只有 1 条通过阈值）。
    """
    budget = max_chars or settings.max_context_chars
    ordered = sorted(items, key=lambda x: -x.score) if items else []
    if not ordered:
        return []

    selected: List[RetrievedItem] = []
    used = 0
    for idx, item in enumerate(ordered):
        text = item.raw_content or item.content or ""
        if idx == 0 and len(text) > budget:
            truncated = text[:TOP1_TRUNCATE_CHARS]
            if item.article_no and not truncated.startswith(item.article_no):
                truncated = f"{item.article_no} {truncated}"
            item.raw_content = truncated
            selected.append(item)
            used += len(truncated)
            continue
        if used + len(text) > budget and selected:
            break
        selected.append(item)
        used += len(text)

    # 保证至少 2 条（若存在）
    if len(selected) < 2 and len(ordered) > len(selected):
        for item in ordered[len(selected):]:
            selected.append(item)
            if len(selected) >= 2:
                break
    return selected


def build_user_prompt(
    question: str,
    items: Sequence[RetrievedItem],
    max_chars: Optional[int] = None,
) -> str:
    """组装用户提示：编号上下文 + 用户问题 + 回答要求。

    空证据抛业务异常，由上层触发拒答（docs/05 §5）。
    """
    if not items:
        raise BizError(ErrorCode.INTERNAL_ERROR, "参考条文为空，无法组装 Prompt")

    selected = trim_context(items, max_chars)
    entries = [format_entry(i, item) for i, item in enumerate(selected, start=1)]
    context_block = USER_HEADER + "\n" + "\n\n".join(entries)
    return f"{context_block}\n\n{USER_QUESTION}\n{question.strip()}\n\n{USER_REQUIREMENT}"


def build_messages(
    question: str,
    items: Sequence[RetrievedItem],
    max_chars: Optional[int] = None,
) -> list[dict]:
    """构造 ChatOpenAI 消息列表（system + user）。

    settings.answer_style_enabled 为真时在 system 末尾追加「结论先行 + 限长」要求，
    用于压缩长回答的生成耗时；默认关闭，保持 v1.3 行为不变。
    """
    system_prompt = SYSTEM_PROMPT
    if settings.answer_style_enabled:
        system_prompt = (
            SYSTEM_PROMPT
            + "\n\n"
            + ANSWER_STYLE_PROMPT.format(max_chars=settings.answer_style_max_chars)
        )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": build_user_prompt(question, items, max_chars)},
    ]


def effective_prompt_version() -> str:
    """落库用的提示词版本号：精简模式单独标记，便于评测/回滚时区分样本。"""
    if settings.answer_style_enabled:
        return f"{PROMPT_VERSION}+concise{settings.answer_style_max_chars}"
    return PROMPT_VERSION


# --------------------------------------------------------------------------- #
#  标准拒答话术（docs/05 §5）
# --------------------------------------------------------------------------- #
REFUSAL_TEMPLATE = """根据现有知识库，暂未检索到与「{question}」直接相关的制度规定。

建议您可以：
1. 换用制度原文中的表述重新提问，例如「{suggested_query}」；
2. 在「关键词检索」中直接搜索：{top_keywords}；
3. 确认该问题是否属于当前知识库范围（银行监管 / 证券行业 / 保险制度）。"""


def build_refusal_answer(
    question: str,
    suggested_query: str = "",
    top_keywords: Sequence[str] = (),
) -> str:
    return REFUSAL_TEMPLATE.format(
        question=question.strip(),
        suggested_query=suggested_query or question.strip(),
        top_keywords="、".join(top_keywords) or "相关制度名称、条号或专业术语",
    )


def build_no_coverage_note(
    missing_terms: Sequence[str] = (),
    containment: float = 0.0,
) -> str:
    """「知识库未覆盖该主题」的补充说明（docs/05 §5.4）。

    追加在模型已经流出的拒答文本之后——流式文本无法撤回，只能补充说明。
    措辞避免绝对断言（「可能尚未收录」）：覆盖判定是字符级启发式，可能把
    口语化提问误判为未覆盖，用「可能」+「建议换用原文表述」留出纠错空间。
    """
    terms = "、".join(f"「{t}」" for t in list(missing_terms)[:3])
    core = (
        f"检索到的制度文件里没有出现{terms}相关的条文"
        if terms
        else "检索到的制度文件与该问题的主题不相关"
    )
    return (
        f"\n\n【知识库未覆盖】{core}"
        f"（问题与证据的字面重合度 {containment:.0%}），该主题可能尚未收录，"
        "因此不再列出相关度不足的参考条文。如确需结论，建议换用制度原文的表述，"
        "或补充业务主体与环节后重试。"
    )

