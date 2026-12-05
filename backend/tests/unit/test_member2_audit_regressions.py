"""Boundary cases found during the 2026-11-27 member2 data-pipeline audit."""
from docx import Document

from app.rag.chunker import Chunker, ChunkerParams
from app.rag.parser.docx_parser import DocxParser
from app.rag.types import PageContent, ParsedDocument, TextBlock
from app.services.knowledge_point import KnowledgePointService


def parsed(pages):
    return ParsedDocument('audit.pdf','.pdf',pages,'ocr',{})


def test_short_article_does_not_absorb_an_oversized_next_article():
    body='第一条 本办法适用。\n第二条 '+('需要完整保留的条文内容。'*400)
    page=PageContent(1,[TextBlock('text',body,1)],len(body),False)
    chunks=Chunker(ChunkerParams()).split(parsed([page]),'测试制度')
    assert len(chunks)>2
    assert max(len(c.raw_content) for c in chunks)<=800
    assert chunks[0].article_no=='第一条'
    assert all(c.article_no=='第二条' for c in chunks[1:])


def test_chunk_self_check_warns_when_ocr_article_range_goes_backwards():
    body='第十五条 监管部门应当开展日常检查并留存相关记录。'
    body+='\n第十条 监管部门应当复核评级并根据需要调整。'
    page=PageContent(1,[TextBlock('text',body,1)],len(body),True)
    chunks=Chunker().split(parsed([page]))
    warnings=Chunker.self_check(chunks)
    assert any('条号区间倒序' in warning and '第十五条~第十条' in warning for warning in warnings)


def test_chunk_self_check_accepts_ascending_chinese_article_range():
    body='第十五条 监管部门应当开展日常检查并留存相关记录。'
    body+='\n第十六条 监管部门应当复核评级并根据需要调整。'
    page=PageContent(1,[TextBlock('text',body,1)],len(body),True)
    chunks=Chunker().split(parsed([page]))
    assert not any('条号区间倒序' in warning for warning in Chunker.self_check(chunks))


def test_ocr_article_chunks_keep_their_origin_type():
    body='第一条 '+('本机构应当履行审慎管理义务。'*12)
    page=PageContent(1,[TextBlock('text',body,1)],len(body),True)
    assert {c.source_type for c in Chunker().split(parsed([page]))}=={'ocr'}


def test_plain_ocr_chunks_keep_their_origin_type():
    body='没有条号的扫描图片内容，应当保留其OCR来源。'*30
    page=PageContent(1,[TextBlock('text',body,1)],len(body),True)
    assert {c.source_type for c in Chunker().split(parsed([page]))}=={'ocr'}


def test_docx_table_stays_between_its_surrounding_paragraphs(tmp_path):
    file=tmp_path/'ordered.docx'
    doc=Document()
    doc.add_paragraph('第一条 表前文字。')
    table=doc.add_table(rows=2, cols=2)
    table.cell(0,0).text='指标'
    table.cell(0,1).text='要求'
    table.cell(1,0).text='比率'
    table.cell(1,1).text='不得低于测试值'
    doc.add_paragraph('第二条 表后文字。')
    doc.save(file)
    blocks=DocxParser().parse(str(file)).pages[0].blocks
    assert [b.type for b in blocks]==['text','table','text']
    assert blocks[0].text.startswith('第一条')
    assert blocks[-1].text.startswith('第二条')


def test_docx_warns_that_page_numbers_are_logical_not_pdf_pages(tmp_path):
    file=tmp_path/'logical_pages.docx'
    doc=Document()
    doc.add_paragraph('某项制度的正文内容。')
    doc.save(file)
    result=DocxParser().parse(str(file))
    assert any('固定页码' in warning for warning in result.warnings)


def test_banking_deposit_insurance_subcategory_is_importable():
    row={'title':'存款保险的最高偿付限额是多少？',
        'content':'同一存款人在同一家投保机构的本金和利息合并计算，限额内全额偿付。',
        'category':'banking','sub_category':'存款保险','verify_status':'doubted','status':'draft',
        'timeliness':'effective','difficulty':'1'}
    assert KnowledgePointService._validate_import_row(row) is None


def test_attachment_does_not_inherit_the_final_article_number():
    body='第二十三条 '+('正文应当保留完整。'*20)+'\n附件：监管评级指标表\n表格的扫描识别文字。'
    page=PageContent(10,[TextBlock('text',body,10)],len(body),True)
    chunks=Chunker().split(parsed([page]))
    assert chunks[0].article_no=='第二十三条'
    assert chunks[-1].article_no is None
    assert '附件' not in chunks[0].raw_content
    assert '附件' in chunks[-1].raw_content


def test_securities_review_batch_category_matches_integrated_backend():
    row={'title':'证券发行交易和监管适用哪些要求？','content':'证券发行、交易与监管应当遵守相应的制度规定。',
        'category':'securities','sub_category':'证券发行交易与监管','verify_status':'passed','status':'draft'}
    assert KnowledgePointService._validate_import_row(row) is None
