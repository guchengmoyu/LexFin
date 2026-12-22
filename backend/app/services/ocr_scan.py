"""测评页「PDF 扫描识别」：不落库地解析扫描件，返回逐页 OCR 结果与质量信息。

用于管理员在正式入库前验证扫描 PDF / 图片的 OCR 效果：
- PDF 默认逐页做版面判断：有文本层的页面保留文本层，若同时检测到
  有效图片，再对图片区域补做 OCR；无文本层的扫描页走整页 OCR；
- 无文本层、无有效图片的空白页跳过 OCR，不再因为字数少误识别整页；
- ``force_ocr=True`` 可强制对指定页重新 OCR，便于对比识别效果；
- PDF 未指定结束页时默认从起始页扫描到末页；图片（PNG / JPG / TIFF）单页走 OCR；
- 单次最多测试 100 页。
"""
from __future__ import annotations

import io
import time
from pathlib import Path
from typing import Any, List, Optional, Tuple

from loguru import logger

from app.core.config import settings
from app.services.scan_grid import scan_grid
from app.core.constants import ErrorCode
from app.core.exceptions import BizError
from app.rag.parser.ocr_engine import ocr_engine
from app.utils.file import check_extension, check_magic, check_size, md5_bytes


SCAN_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".tiff"}
MAX_SCAN_PAGES = 100
# 过滤页眉 logo、小图标等装饰性图片；达到阈值的图片才可能是承载信息的图表/示意图。
MIN_IMAGE_AREA_RATIO = 0.02
MIN_IMAGE_SIDE_PT = 24.0
MIN_IMAGE_PIXELS = 48


def _visible_len(text: str) -> int:
    return len("".join((text or "").split()))


def _meaningful_image_rects(page: Any, fitz: Any) -> Tuple[List[Any], float]:
    """返回页面上值得 OCR 的图片区域（已裁到页面内）及图片面积占页面比例。"""
    page_rect = page.rect
    page_area = abs(page_rect.get_area()) or 1.0
    regions: List[Any] = []
    seen = set()
    for info in page.get_image_info(xrefs=True) or []:
        try:
            rect = fitz.Rect(info.get("bbox")) & page_rect
        except Exception:
            continue
        if rect.is_empty or rect.width < MIN_IMAGE_SIDE_PT or rect.height < MIN_IMAGE_SIDE_PT:
            continue
        pixel_w = int(info.get("width") or 0)
        pixel_h = int(info.get("height") or 0)
        if pixel_w < MIN_IMAGE_PIXELS or pixel_h < MIN_IMAGE_PIXELS:
            continue
        if rect.get_area() / page_area < MIN_IMAGE_AREA_RATIO:
            continue
        key = tuple(round(v, 1) for v in (rect.x0, rect.y0, rect.x1, rect.y1))
        if key in seen:
            continue
        seen.add(key)
        regions.append(rect)
    regions.sort(key=lambda r: (round(r.y0, 1), round(r.x0, 1)))
    coverage = min(1.0, sum(r.get_area() for r in regions) / page_area)
    return regions, coverage * 100


def _resolve_range(total: int, page_start: int, page_end: Optional[int]) -> Tuple[int, int]:
    if page_start < 1:
        raise BizError(ErrorCode.PARAM_INVALID, "起始页必须大于等于 1")
    if page_start > total:
        raise BizError(ErrorCode.PARAM_INVALID, f"起始页 {page_start} 超出文档总页数（共 {total} 页）")
    if page_end is None:
        page_end = total
    else:
        if page_end < page_start:
            raise BizError(ErrorCode.PARAM_INVALID, "结束页不能小于起始页")
        page_end = min(page_end, total)
    if page_end - page_start + 1 > MAX_SCAN_PAGES:
        raise BizError(ErrorCode.PARAM_INVALID, f"单次最多测试 {MAX_SCAN_PAGES} 页，请缩小页码范围")
    return page_start, page_end


def _ocr_one(image: Any, cache_path: Path, page_no: int) -> Tuple[str, float, int, Optional[str]]:
    """对一页图片执行 OCR，返回 (文本, 置信度, 耗时 ms, 质量提示)。"""
    started = time.perf_counter()
    paragraphs, avg_conf = ocr_engine.ocr_image(image, cache_path=cache_path)
    text = "\n".join(p for p in paragraphs if p.strip())
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    if not text.strip():
        warning = "该页未识别到有效文本，请检查扫描清晰度或提高 OCR DPI"
    else:
        warning = ocr_engine.quality_check(text, avg_conf)
    return text, avg_conf, elapsed_ms, warning


def _page_result(
    page_no: int,
    text: str,
    used_ocr: bool,
    elapsed_ms: int,
    avg_confidence: Optional[float] = None,
    warning: Optional[str] = None,
    *,
    mode: str = "text",
    text_layer_text: str = "",
    ocr_text: str = "",
    image_count: int = 0,
    image_coverage: float = 0.0,
) -> dict:
    paragraphs = [part.strip() for part in (text or "").split("\n\n") if part.strip()]
    return {
        "page_no": page_no,
        "mode": mode,
        "used_ocr": used_ocr,
        "text": text or "",
        "paragraphs": paragraphs,
        "text_layer_text": text_layer_text or "",
        "ocr_text": ocr_text or "",
        "text_layer_chars": _visible_len(text_layer_text),
        "ocr_chars": _visible_len(ocr_text),
        "image_count": image_count,
        "image_coverage": round(float(image_coverage), 1),
        "char_count": _visible_len(text_layer_text) + _visible_len(ocr_text),
        "avg_confidence": round(float(avg_confidence), 1) if avg_confidence is not None else None,
        "elapsed_ms": elapsed_ms,
        "warning": warning,
    }


def _scan_image(data: bytes, file_name: str, engine_detail: str) -> dict:
    try:
        from PIL import Image

        image = Image.open(io.BytesIO(data))
    except Exception as exc:
        raise BizError(ErrorCode.FILE_EMPTY, "无法读取图片文件，文件可能已损坏") from exc

    cache = Path(settings.ocr_cache_dir) / md5_bytes(data) / "p1.json"
    try:
        text, conf, elapsed_ms, warning = _ocr_one(image, cache, 1)
    except Exception as exc:
        logger.warning("OCR 预览图片失败: {}", exc)
        raise BizError(ErrorCode.OCR_UNAVAILABLE, f"OCR 识别失败：{str(exc)[:160]}") from exc

    pages = [
        _page_result(
            1,
            text,
            True,
            elapsed_ms,
            conf,
            warning,
            mode="ocr",
            ocr_text=text,
        )
    ]
    if settings.ocr_engine == "paddle":
        pages[0]["grid"] = scan_grid(image, cache)
    warnings = [f"第 1 页：{warning}"] if warning else []
    return {
        "file_name": file_name,
        "file_type": "image",
        "file_size": len(data),
        "page_count": 1,
        "start_page": 1,
        "end_page": 1,
        "force_ocr": True,
        "parse_method": "ocr",
        "ocr_page_count": 1,
        "text_layer_pages": 0,
        "blank_page_count": 0,
        "image_region_count": 0,
        "total_chars": pages[0]["char_count"],
        "avg_confidence": pages[0]["avg_confidence"],
        "elapsed_ms": elapsed_ms,
        "warnings": warnings,
        "pages": pages,
        "engine": engine_detail,
        "ocr_lang": settings.ocr_lang,
        "ocr_dpi": settings.ocr_dpi,
    }


def _scan_pdf(
    data: bytes,
    file_name: str,
    page_start: int,
    page_end: Optional[int],
    force_ocr: bool,
) -> dict:
    engine_detail = None
    try:
        import fitz  # PyMuPDF
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - deployment dependencies are installed
        raise BizError(ErrorCode.PARSE_FAILED, "PDF 解析组件或 Pillow 未安装") from exc

    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise BizError(ErrorCode.PARSE_FAILED, "文件已加密或损坏，无法解析") from exc
    if doc.needs_pass:
        doc.close()
        raise BizError(ErrorCode.PARSE_FAILED, "文件已加密或损坏，无法解析")

    try:
        page_count = doc.page_count
        if page_count <= 0:
            raise BizError(ErrorCode.PARSE_FAILED, "PDF 不含任何页面")
        start, end = _resolve_range(page_count, page_start, page_end)
        cache_dir = Path(settings.ocr_cache_dir) / md5_bytes(data)
        pages: List[dict] = []
        warnings: List[str] = []

        for page_no in range(start, end + 1):
            page = doc[page_no - 1]
            raw_text = page.get_text("text") or ""
            started = time.perf_counter()
            raw_text = raw_text.strip()
            text_chars = _visible_len(raw_text)
            if force_ocr:
                image_rects, image_coverage = [], 0.0
            else:
                image_rects, image_coverage = _meaningful_image_rects(page, fitz)

            if engine_detail is None and (force_ocr or image_rects):
                engine_detail = _require_engine()

            # 1) 有文本层：保留文本层。仅当页面还含有效图片时，对图片区域补 OCR。
            if text_chars > 0 and image_rects and not force_ocr:
                ocr_parts: List[str] = []
                conf_weight = 0.0
                conf_total = 0.0
                image_warnings: List[str] = []
                for index, rect in enumerate(image_rects, start=1):
                    try:
                        pixmap = page.get_pixmap(dpi=settings.ocr_dpi, clip=rect)
                        image = Image.open(io.BytesIO(pixmap.tobytes("png")))
                        part_text, conf, part_ms, part_warning = _ocr_one(
                            image,
                            cache_dir / f"p{page_no}_img{index}.json",
                            page_no,
                        )
                    except Exception as exc:
                        logger.warning("OCR 预览第 {} 页图片 {} 失败: {}", page_no, index, exc)
                        image_warnings.append(f"图片 {index} OCR 识别失败：{str(exc)[:120]}")
                        continue
                    if part_text.strip():
                        ocr_parts.append(part_text.strip())
                        weight = max(1, _visible_len(part_text))
                        conf_weight += conf * weight
                        conf_total += weight
                    if part_warning:
                        image_warnings.append(f"图片 {index}：{part_warning}")
                ocr_text = "\n\n".join(ocr_parts)
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                warning = "；".join(image_warnings) if image_warnings else None
                combined = raw_text
                if ocr_text:
                    combined = f"{raw_text}\n\n【图片 OCR】\n{ocr_text}"
                pages.append(
                    _page_result(
                        page_no,
                        combined,
                        True,
                        elapsed_ms,
                        conf_weight / conf_total if conf_total else None,
                        warning,
                        mode="mixed",
                        text_layer_text=raw_text,
                        ocr_text=ocr_text,
                        image_count=len(image_rects),
                        image_coverage=image_coverage,
                    )
                )
                if warning:
                    warnings.append(f"第 {page_no} 页：{warning}")
                continue

            # 2) 纯文本层页：不需要 OCR。
            if text_chars > 0 and not force_ocr:
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                pages.append(
                    _page_result(
                        page_no,
                        raw_text,
                        False,
                        elapsed_ms,
                        mode="text",
                        text_layer_text=raw_text,
                    )
                )
                continue

            # 3) 无文本层且无有效图片：空白页，跳过 OCR（强制 OCR 时除外）。
            if not force_ocr and not image_rects:
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                pages.append(_page_result(page_no, "", False, elapsed_ms, mode="blank"))
                continue

            # 4) 无文本层的扫描页（或强制 OCR）：整页 OCR。
            try:
                pixmap = page.get_pixmap(dpi=settings.ocr_dpi)
                image = Image.open(io.BytesIO(pixmap.tobytes("png")))
                text, conf, elapsed_ms, warning = _ocr_one(
                    image, cache_dir / f"p{page_no}.json", page_no
                )
            except Exception as exc:
                logger.warning("OCR 预览第 {} 页失败: {}", page_no, exc)
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                pages.append(
                    _page_result(
                        page_no,
                        "",
                        True,
                        elapsed_ms,
                        None,
                        f"OCR 识别失败：{str(exc)[:160]}",
                        mode="ocr",
                    )
                )
                warnings.append(f"第 {page_no} 页 OCR 识别失败：{str(exc)[:160]}")
                continue

            pages.append(
                _page_result(
                    page_no,
                    text,
                    True,
                    elapsed_ms,
                    conf,
                    warning,
                    mode="ocr",
                    ocr_text=text,
                )
            )
            if settings.ocr_engine == "paddle":
                pages[-1]["grid"] = scan_grid(image, cache_dir / f"p{page_no}.json")
            if warning:
                warnings.append(f"第 {page_no} 页：{warning}")

        ocr_count = sum(1 for p in pages if p["used_ocr"])
        non_blank = [p for p in pages if p["mode"] != "blank"]
        page_modes = {p["mode"] for p in non_blank}
        if not non_blank:
            parse_method = "blank"
        elif page_modes == {"text"}:
            parse_method = "text"
        elif page_modes == {"ocr"}:
            parse_method = "ocr"
        else:
            parse_method = "mixed"
        confidences = [p["avg_confidence"] for p in pages if p["avg_confidence"] is not None]
        return {
            "file_name": file_name,
            "file_type": "pdf",
            "file_size": len(data),
            "page_count": page_count,
            "start_page": start,
            "end_page": end,
            "force_ocr": force_ocr,
            "parse_method": parse_method,
            "ocr_page_count": ocr_count,
            "text_layer_pages": sum(1 for p in pages if p["text_layer_chars"] > 0),
            "blank_page_count": sum(1 for p in pages if p["mode"] == "blank"),
            "image_region_count": sum(p["image_count"] for p in pages),
            "total_chars": sum(p["char_count"] for p in pages),
            "avg_confidence": round(sum(confidences) / len(confidences), 1) if confidences else None,
            "elapsed_ms": sum(p["elapsed_ms"] for p in pages),
            "warnings": warnings,
            "pages": pages,
            "engine": engine_detail or "PyMuPDF（未调用 OCR）",
            "ocr_lang": settings.ocr_lang,
            "ocr_dpi": settings.ocr_dpi,
        }
    finally:
        doc.close()


def scan_preview(
    file_name: str,
    data: bytes,
    page_start: int = 1,
    page_end: Optional[int] = None,
    force_ocr: bool = False,
) -> dict:
    """OCR 试跑入口（不写数据库、不入向量库）。"""
    ext = check_extension(file_name)
    if ext not in SCAN_EXTENSIONS:
        raise BizError(
            ErrorCode.FILE_TYPE_NOT_ALLOWED,
            "扫描识别测试仅支持 PDF 或常见图片格式（PNG/JPG/TIFF）",
        )
    check_size(len(data))
    check_magic(ext, data[:16])

    if ext == ".pdf":
        return _scan_pdf(data, file_name, page_start, page_end, force_ocr)
    return _scan_image(data, file_name, _require_engine())


def _require_engine() -> str:
    ok, detail = ocr_engine.available()
    if not ok:
        raise BizError(ErrorCode.OCR_UNAVAILABLE, f"OCR 引擎不可用：{detail}")

    return detail
