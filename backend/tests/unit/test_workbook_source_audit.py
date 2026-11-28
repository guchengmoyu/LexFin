"""Source-page verification must preserve table numbers and ambiguous quotes."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace


spec = importlib.util.spec_from_file_location(
    "workbook_source_audit", Path(__file__).parents[2] / "scripts/audit_workbook_sources.py"
)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def test_page_body_retains_body_numbers_and_drops_centered_page_footer():
    lines = [
        {"bbox": (10, 100, 100, 120), "spans": [{"text": "第一条 应保留指标"}]},
        {"bbox": (10, 130, 30, 150), "spans": [{"text": "100"}]},
        {"bbox": (48, 950, 52, 960), "spans": [{"text": "1"}]},
    ]
    page = SimpleNamespace(number=0, rect=SimpleNamespace(height=1000, width=100),
                           get_text=lambda _: {"blocks": [{"lines": lines}]})
    assert audit.page_body(page) == "第一条应保留指标100"


def evidence(pages):
    result = audit.PdfEvidence.__new__(audit.PdfEvidence)
    result.pages = pages
    result.text = ''.join(pages)
    result.ends = []
    size = 0
    for page in pages:
        size += len(page)
        result.ends.append(size)
    return result


def test_source_quote_maps_to_both_physical_pages():
    pdf = evidence(['第一条正文前半', '正文后半第二条'])
    assert pdf.locate('正文前半\n正文后半') == (1, 2)


def test_repeated_quote_is_ambiguous_and_is_not_auto_corrected():
    pdf = evidence(['第一条正文', '第二条正文'])
    assert pdf.locate('正文') is None
    assert pdf.locate('完全不存在的引文') is None


def test_repeated_quote_can_be_located_only_with_unique_article_context():
    pdf = evidence(['第一条相同义务。', '第二条相同义务。'])
    pdf.article_ranges = {'第一条': [(0, len(pdf.pages[0]))],
                          '第二条': [(len(pdf.pages[0]), len(pdf.text))]}
    assert pdf.locate('相同义务。', '第一条') == (1, 1)
    assert pdf.locate('相同义务。', '第二条') == (2, 2)
    assert pdf.locate('相同义务。', '第三条') is None
