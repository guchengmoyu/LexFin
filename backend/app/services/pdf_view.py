"""PDF 原文页面预览：渲染对应页并定位命中的条文区域。

定位不依赖 PyMuPDF 的 search_for：从 PDF 抽取出的文本经常在中文/数字之间
多出空格、全半角标点不一致，检索片段的 Markdown 前缀也会干扰匹配。这里将
文本与查询做同一套归一化，建立归一化字符到原始字符 bbox 的映射来还原坐标。
"""
from __future__ import annotations

import base64
import html
import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple

import fitz
from sqlalchemy.orm import Session

from app.core.constants import ErrorCode
from app.core.exceptions import BizError
from app.services.document import document_service

RENDER_ZOOM = 1.75
MAX_QUERY_CHARS = 4000
MIN_FUZZY_CHARS = 8


def _normalize(value: str) -> str:
    """把不同排版形态压成同一种可比较的文本（只保留字母/数字/汉字）。"""
    value = html.unescape(value or "")
    value = re.sub(r"<[^>]+>", "", value)
    # 检索片段的来源标记（如【表】【文档名｜...｜第八条】）不是正文。
    value = re.sub(r"^\s*(?:【[^】]{1,300}】\s*)+", "", value)
    value = unicodedata.normalize("NFKC", value).lower()
    return "".join(ch for ch in value if ch.isalnum())[:MAX_QUERY_CHARS]


class _PageText:
    """一页 PDF 的归一化文字及每个字符对应的原始坐标。"""

    __slots__ = ("text", "line_ids", "boxes", "width", "height")

    def __init__(self, page: "fitz.Page") -> None:
        text: List[str] = []
        line_ids: List[int] = []
        boxes: List[Tuple[float, float, float, float]] = []
        line_id = 0
        raw = page.get_text("rawdict")
        for block in raw.get("blocks", []):
            if block.get("type", 0) != 0:
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    for char in span.get("chars", []):
                        normalized = unicodedata.normalize("NFKC", char.get("c", "")).lower()
                        for ch in normalized:
                            if not ch.isalnum():
                                continue
                            text.append(ch)
                            line_ids.append(line_id)
                            boxes.append(tuple(char["bbox"]))
                line_id += 1
        self.text = "".join(text)
        self.line_ids = line_ids
        self.boxes = boxes
        self.width = float(page.rect.width)
        self.height = float(page.rect.height)

    def highlight(self, start: int, end: int) -> Tuple[Dict[str, float], List[Dict[str, float]]]:
        """把 [start, end) 的字符范围按行合成矩形，再给出包含全部行的外接框。"""
        grouped: Dict[int, List[float]] = {}
        for index in range(start, end):
            lid = self.line_ids[index]
            x0, y0, x1, y1 = self.boxes[index]
            box = grouped.get(lid)
            if box is None:
                grouped[lid] = [x0, y0, x1, y1]
            else:
                box[0] = min(box[0], x0)
                box[1] = min(box[1], y0)
                box[2] = max(box[2], x1)
                box[3] = max(box[3], y1)

        rects: List[Dict[str, float]] = []
        all_x0 = all_y0 = float("inf")
        all_x1 = all_y1 = float("-inf")
        for x0, y0, x1, y1 in grouped.values():
            all_x0, all_y0 = min(all_x0, x0), min(all_y0, y0)
            all_x1, all_y1 = max(all_x1, x1), max(all_y1, y1)
            # 行框略放宽，避免描边压到文字。
            padded = [
                max(0.0, x0 - 1.2),
                max(0.0, y0 - 1.2),
                min(self.width, x1 + 1.2),
                min(self.height, y1 + 1.2),
            ]
            rects.append({"x": round(padded[0], 2), "y": round(padded[1], 2),
                          "width": round(padded[2] - padded[0], 2),
                          "height": round(padded[3] - padded[1], 2)})

        # 外接框在行框基础上再留出少量空白，让画框不贴字。
        bx0 = max(0.0, all_x0 - 3.0)
        by0 = max(0.0, all_y0 - 3.0)
        bx1 = min(self.width, all_x1 + 3.0)
        by1 = min(self.height, all_y1 + 3.0)
        box = {"x": round(bx0, 2), "y": round(by0, 2),
               "width": round(bx1 - bx0, 2), "height": round(by1 - by0, 2)}
        return box, rects


def _build_page(page: "fitz.Page") -> _PageText:
    return _PageText(page)


def _match_info(pmap: _PageText, query: str, start: int, end: int,
                kind: str, score: float) -> Dict[str, Any]:
    box, rects = pmap.highlight(start, end)
    return {"match_type": kind, "match_score": score, "box": box, "rects": rects}


def locate_in_pdf(
    pdf: "fitz.Document",
    page_no: int,
    text: Optional[str] = None,
    article_no: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """在 PDF 中定位点击的检索片段。

    返回 ``page_no/box/rects/match_type/match_score``；完全无法定位返回 None。
    优先使用点击处给出的页号，再向相邻页扩展，因此翻页偏移也能找到。
    """
    total = pdf.page_count
    if total <= 0:
        return None
    hint = min(max(page_no, 1), total)
    pages = sorted(range(1, total + 1), key=lambda p: (abs(p - hint), p))
    cache: Dict[int, _PageText] = {}

    def page_text(page: int) -> _PageText:
        if page not in cache:
            cache[page] = _build_page(pdf[page - 1])
        return cache[page]

    query = _normalize(text or "")
    if query:
        # 1) 归一化后的精确子串：字符级映射可直接得到精确坐标。
        for page in pages:
            pmap = page_text(page)
            pos = pmap.text.find(query)
            if pos >= 0:
                info = _match_info(pmap, query, pos, pos + len(query), "exact", 1.0)
                info["page_no"] = page
                return info

        # 2) 模糊子串：页面 OCR/抽取与知识库正文可能有少量差异。
        best: Optional[Tuple[int, int, int, int, int]] = None  # (size, distance, page, start, end)
        matcher_query = query
        for page in pages:
            pmap = page_text(page)
            if len(pmap.text) < MIN_FUZZY_CHARS:
                continue
            match = SequenceMatcher(None, matcher_query, pmap.text, autojunk=False).find_longest_match(
                0, len(matcher_query), 0, len(pmap.text)
            )
            if match.size < MIN_FUZZY_CHARS:
                continue
            candidate = (match.size, -abs(page - hint), page, match.b, match.b + match.size)
            if best is None or candidate > best:
                best = candidate
        if best is not None:
            size, _neg_distance, page, start, end = best
            pmap = page_text(page)
            score = round(size / max(1, len(query)), 3)
            info = _match_info(pmap, query, start, end, "fuzzy", score)
            info["page_no"] = page
            return info

    # 3) 正文差异过大时至少定位到条号所在页（只框出条号标题）。
    article = _normalize(article_no or "")
    if article:
        for page in pages:
            pmap = page_text(page)
            pos = pmap.text.find(article)
            if pos >= 0:
                info = _match_info(pmap, article, pos, pos + len(article), "article", 0.0)
                info["page_no"] = page
                return info
    return None


def pdf_page_view(
    db: Session,
    doc_id: int,
    page: int,
    text: Optional[str] = None,
    article_no: Optional[str] = None,
) -> Dict[str, Any]:
    """渲染指定文档的指定页；若给了检索片段则定位并返回高亮坐标。"""
    doc = document_service.get(db, doc_id)
    if (doc.file_ext or "").lower() != ".pdf":
        raise BizError(ErrorCode.PARAM_INVALID, "只有 PDF 原文档支持页面预览")
    path, _file_name = document_service.download_path(db, doc_id)
    try:
        pdf = fitz.open(path)
    except Exception as exc:  # pragma: no cover - damaged files are environment-specific
        raise BizError(ErrorCode.PARSE_FAILED, "PDF 原文档无法打开") from exc
    try:
        total = pdf.page_count
        if total <= 0:
            raise BizError(ErrorCode.PARSE_FAILED, "PDF 原文档没有可显示的页面")
        if page < 1 or page > total:
            raise BizError(ErrorCode.PAGE_OUT_OF_RANGE, f"页码超出范围（1-{total}）")
        hit = locate_in_pdf(pdf, page, text, article_no) if (text or article_no) else None
        actual_page = int(hit["page_no"]) if hit else page
        pdf_page = pdf[actual_page - 1]
        pix = pdf_page.get_pixmap(matrix=fitz.Matrix(RENDER_ZOOM, RENDER_ZOOM), alpha=False)
        image = base64.b64encode(pix.tobytes("png")).decode("ascii")
        return {
            "document_id": doc.id,
            "title": doc.title,
            "file_name": doc.file_name,
            "requested_page": page,
            "page_no": actual_page,
            "page_count": total,
            "width": round(float(pdf_page.rect.width), 2),
            "height": round(float(pdf_page.rect.height), 2),
            "image": f"data:image/png;base64,{image}",
            "rects": hit["rects"] if hit else [],
            "box": hit["box"] if hit else None,
            "match_type": hit["match_type"] if hit else "none",
            "match_score": hit["match_score"] if hit else 0.0,
        }
    finally:
        pdf.close()
