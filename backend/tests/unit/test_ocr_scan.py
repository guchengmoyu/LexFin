import io
from pathlib import Path

import fitz
import pytest
from PIL import Image

from app.core.exceptions import BizError
from app.rag.parser.ocr_engine import ocr_engine
from app.services.ocr_scan import scan_preview


def _text_pdf(pages: int = 1) -> bytes:
    doc = fitz.open()
    for index in range(pages):
        page = doc.new_page(width=500, height=700)
        page.insert_text(
            (40, 70),
            f"Article {index + 1} Commercial banks shall maintain adequate capital.",
            fontsize=14,
        )
    data = doc.tobytes()
    doc.close()
    return data


def _scanned_pdf(pages: int = 1) -> bytes:
    source = fitz.open()
    for index in range(pages):
        page = source.new_page(width=500, height=700)
        page.insert_text((40, 70), f"Scanned page {index + 1} test content", fontsize=18)
        image_bytes = page.get_pixmap(dpi=100).tobytes("png")
        image_only = fitz.open()
        target = image_only.new_page(width=500, height=700)
        target.insert_image(target.rect, stream=image_bytes)
        source.delete_page(page.number)
        source.insert_pdf(image_only)
        image_only.close()
    data = source.tobytes()
    source.close()
    return data


def _blank_pdf() -> bytes:
    doc = fitz.open()
    doc.new_page(width=500, height=700)
    data = doc.tobytes()
    doc.close()
    return data


def _picture(width: int = 600, height: int = 300) -> bytes:
    image = Image.new("RGB", (width, height), "white")
    painter = Image.new("RGB", (width, height), "#dce8ff")
    image.paste(painter.crop((0, 0, width, 10)), (0, 0))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _text_with_images(images: list[tuple[tuple[float, float, float, float], bytes]]) -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=500, height=700)
    page.insert_text(
        (40, 70),
        "Article 26 Commercial banks shall maintain adequate capital and disclose risk information.",
        fontsize=12,
    )
    for rect, image in images:
        page.insert_image(fitz.Rect(rect), stream=image)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture
def fake_ocr(monkeypatch):
    calls = []

    monkeypatch.setattr(ocr_engine, "available", lambda: (True, "Tesseract test"))

    def fake_ocr_image(image, cache_path=None):
        calls.append(str(cache_path) if cache_path else "")
        return ["第二十六条 商业银行各级资本充足率不得低于规定要求。"], 92.3

    monkeypatch.setattr(ocr_engine, "ocr_image", fake_ocr_image)
    return calls


def test_text_never_initializes_ocr(monkeypatch):
    monkeypatch.setattr(ocr_engine, "available", lambda: pytest.fail("unexpected OCR init"))
    assert scan_preview("digital.pdf", _text_pdf())["parse_method"] == "text"


def test_text_pdf_skips_ocr_without_force(fake_ocr):
    result = scan_preview("digital.pdf", _text_pdf())

    assert result["parse_method"] == "text"
    assert result["ocr_page_count"] == 0
    assert result["avg_confidence"] is None
    assert result["pages"][0]["used_ocr"] is False
    assert "Commercial banks" in result["pages"][0]["text"]
    assert result["pages"][0]["mode"] == "text"
    assert result["blank_page_count"] == 0
    assert fake_ocr == []


def test_blank_page_skips_ocr(fake_ocr):
    result = scan_preview("blank.pdf", _blank_pdf())

    assert result["parse_method"] == "blank"
    assert result["ocr_page_count"] == 0
    assert result["blank_page_count"] == 1
    assert result["pages"][0]["mode"] == "blank"
    assert result["pages"][0]["used_ocr"] is False
    assert result["pages"][0]["char_count"] == 0
    assert fake_ocr == []


def test_sparse_text_page_keeps_text_layer_without_ocr(fake_ocr):
    doc = fitz.open()
    page = doc.new_page(width=500, height=700)
    page.insert_text((40, 70), "Short heading only", fontsize=14)
    data = doc.tobytes()
    doc.close()

    result = scan_preview("sparse.pdf", data)

    assert result["parse_method"] == "text"
    assert result["ocr_page_count"] == 0
    assert result["pages"][0]["mode"] == "text"
    assert result["pages"][0]["text_layer_text"] == "Short heading only"
    assert fake_ocr == []


def test_text_page_with_meaningful_image_does_both(fake_ocr):
    result = scan_preview(
        "hybrid.pdf",
        _text_with_images([((50, 180, 450, 380), _picture())]),
    )

    page = result["pages"][0]
    assert result["parse_method"] == "mixed"
    assert result["ocr_page_count"] == 1
    assert result["text_layer_pages"] == 1
    assert result["image_region_count"] == 1
    assert page["mode"] == "mixed"
    assert page["used_ocr"] is True
    assert page["image_count"] == 1
    assert page["image_coverage"] > 20
    assert "Commercial banks" in page["text_layer_text"]
    assert "Commercial banks" not in page["ocr_text"]
    assert page["ocr_text"] == "第二十六条 商业银行各级资本充足率不得低于规定要求。"
    assert "Commercial banks" in page["text"]
    assert "【图片 OCR】" in page["text"]
    assert page["text_layer_chars"] > 0
    assert page["ocr_chars"] > 0
    assert [Path(p).name for p in fake_ocr] == ["p1_img1.json"]


def test_small_decorative_image_does_not_trigger_ocr(fake_ocr):
    result = scan_preview(
        "logo.pdf",
        _text_with_images([((40, 180, 70, 210), _picture(100, 100))]),
    )

    assert result["parse_method"] == "text"
    assert result["ocr_page_count"] == 0
    assert result["image_region_count"] == 0
    assert result["pages"][0]["mode"] == "text"
    assert fake_ocr == []


def test_scanned_pdf_uses_ocr_and_defaults_to_all_remaining_pages(fake_ocr):
    result = scan_preview("scan.pdf", _scanned_pdf(5), page_start=2)

    assert result["page_count"] == 5
    assert result["start_page"] == 2
    assert result["end_page"] == 5
    assert [p["page_no"] for p in result["pages"]] == [2, 3, 4, 5]
    assert result["parse_method"] == "ocr"
    assert result["ocr_page_count"] == 4
    assert result["avg_confidence"] == pytest.approx(92.3)
    assert all(p["used_ocr"] for p in result["pages"])
    assert all(p["mode"] == "ocr" for p in result["pages"])
    assert result["pages"][0]["text"].startswith("第二十六条")
    assert [Path(p).name for p in fake_ocr] == ["p2.json", "p3.json", "p4.json", "p5.json"]


def test_default_range_rejects_more_than_one_hundred_pages(fake_ocr):
    with pytest.raises(BizError, match="最多测试 100 页"):
        scan_preview("long.pdf", _text_pdf(101))


def test_force_ocr_on_text_pdf(fake_ocr):
    result = scan_preview("digital.pdf", _text_pdf(), force_ocr=True)

    assert result["parse_method"] == "ocr"
    assert result["pages"][0]["mode"] == "ocr"
    assert result["pages"][0]["text_layer_text"] == ""
    assert result["force_ocr"] is True
    assert result["pages"][0]["used_ocr"] is True
    assert result["pages"][0]["avg_confidence"] == pytest.approx(92.3)


def test_scan_accepts_one_hundred_pages(fake_ocr):
    result = scan_preview("long.pdf", _text_pdf(100), page_start=1, page_end=100)

    assert result["page_count"] == 100
    assert len(result["pages"]) == 100
    assert result["start_page"] == 1
    assert result["end_page"] == 100
    assert fake_ocr == []


def test_scan_rejects_more_than_one_hundred_pages(fake_ocr):
    with pytest.raises(BizError, match="最多测试 100 页"):
        scan_preview("long.pdf", _text_pdf(101), page_start=1, page_end=101)


def test_image_uses_single_page_ocr(fake_ocr):
    buffer = io.BytesIO()
    Image.new("RGB", (200, 100), "white").save(buffer, format="PNG")

    result = scan_preview("scan.png", buffer.getvalue())

    assert result["file_type"] == "image"
    assert result["page_count"] == 1
    assert result["start_page"] == result["end_page"] == 1
    assert result["ocr_page_count"] == 1
    assert result["pages"][0]["used_ocr"] is True


def test_scan_rejects_unsupported_extension():
    with pytest.raises(BizError, match="仅支持 PDF"):
        scan_preview("notes.txt", b"plain text")
