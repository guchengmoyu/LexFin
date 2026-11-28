from app.rag.parser.pdf_parser import PdfParser
from types import SimpleNamespace
from io import BytesIO

from PIL import Image


def test_full_page_layout_table_repeating_text_layer_is_suppressed():
    page_text = (
        "第一章 总则\n"
        "第一条 为加强商业银行理财业务监督管理,制定本办法。\n"
        "第二条 本办法适用于境内设立的商业银行。"
    )
    table_text = (
        "【表】\n| | 第一章 总则 | |\n|---|---|---|\n"
        "| | 第一条 为加强商业银行理财业务监督管理,制定本办法。 | |\n"
        "| | 第二条 本办法适用于境内设立的商业银行。 | |"
    )

    assert PdfParser._is_duplicate_page_table(table_text, page_text)


def test_local_table_is_preserved_when_page_has_other_text():
    page_text = (
        "第一章 总则。" * 8
        + "表一：产品类别、最低投资金额、风险等级。"
        + "附注：银行还应当披露产品期限和费用。" * 8
    )
    table_text = "【表】\n| 产品类别 | 最低投资金额 | 风险等级 |\n|---|---|---|\n| 公募 | 1元 | 中低 |"

    assert not PdfParser._is_duplicate_page_table(table_text, page_text)


def test_pdfplumber_is_used_when_pymupdf_finds_no_tables(monkeypatch):
    opened = []

    class Pdf:
        pages = [SimpleNamespace(extract_tables=lambda: [[["K", "V"], ["A", "1"]]])]

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def open_pdf(path):
        opened.append(path)
        return Pdf()

    monkeypatch.setitem(
        __import__("sys").modules,
        "pdfplumber",
        SimpleNamespace(open=open_pdf),
    )
    page = SimpleNamespace(
        number=0,
        find_tables=lambda: SimpleNamespace(tables=[]),
    )

    tables = PdfParser()._extract_tables(page, r"D:\data\source.pdf")

    assert opened == [r"D:\data\source.pdf"]
    assert len(tables) == 1
    assert "| K | V |" in tables[0]
    assert "| A | 1 |" in tables[0]


def test_pdf_ocr_emits_low_confidence_and_empty_page_warnings(monkeypatch):
    from app.rag.parser import pdf_parser as parser_module
    from app.core.config import settings

    image_bytes = BytesIO()
    Image.new("RGB", (2, 2), "white").save(image_bytes, format="PNG")

    class Page:
        def get_pixmap(self, **_kwargs):
            return SimpleNamespace(tobytes=lambda _fmt: image_bytes.getvalue())

    class Document:
        def __getitem__(self, _index):
            return Page()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    from app.utils import file as file_utils

    monkeypatch.setattr(parser_module.fitz, "open", lambda _path: Document())
    monkeypatch.setattr(file_utils, "md5_file", lambda _path: "test-hash")
    monkeypatch.setattr(settings, "ocr_cache_dir", "cache-not-created")
    monkeypatch.setattr(settings, "ocr_max_workers", 1)

    calls = iter([
        (["第六条 业务规则"], 45.0),
        ([""], 0.0),
        (["普通表格"], 90.0),
    ])
    monkeypatch.setattr(parser_module.ocr_engine, "ocr_image", lambda *_a, **_kw: next(calls))
    table_flags = iter([False, False, True])
    monkeypatch.setattr(PdfParser, "_has_ruled_table", staticmethod(lambda _image: next(table_flags)))
    warnings = []

    pages = PdfParser()._ocr_pages("scan.pdf", [1, 2, 3], warnings)

    assert [page.page_no for page in pages] == [1, 2, 3]
    assert any("第 1 页" in warning and "置信度 45" in warning for warning in warnings)
    assert any("第 2 页" in warning and "未提取到文本" in warning for warning in warnings)
    assert any("第 3 页" in warning and "行列结构" in warning for warning in warnings)


def test_ocr_pdf_metadata_is_left_for_source_review():
    from app.rag.parser.pdf_parser import PdfParser

    assert PdfParser._metadata_for_parse("乱码标题\n2023年1月30日印发", "scan.pdf", True) == {
        "title": "scan",
        "doc_no": None,
        "issuing_authority": None,
        "publish_date": None,
        "effective_date": None,
    }
