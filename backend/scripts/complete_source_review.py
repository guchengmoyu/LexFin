"""Apply explicit source-reviewed corrections to outstanding records.

No database access. Input is preserved; changes and source hashes are recorded.
Formula transcription was visually checked on capital PDF physical pages 6/42.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re

from docx import Document
import openpyxl

from scripts.audit_workbook_sources import PdfEvidence, compact, style_sheet


ARTICLE = re.compile(r"^(第[零〇一二三四五六七八九十百千\d]+条)")


def docx_articles(path):
    result = {}
    current = None
    for paragraph in Document(path).paragraphs:
        text = re.sub(r"\s+", "", paragraph.text)
        match = ARTICLE.match(text)
        if match:
            current = match.group(1)
            result[current] = text[len(current):]
        elif current:
            result[current] += text
    return result


def complete(xlsx, raw_dir, pending_report, output, report_path):
    if xlsx.resolve() == output.resolve():
        raise ValueError("Write a new workbook, not the input")
    workbook = openpyxl.load_workbook(xlsx)
    if '本次复核' in workbook.sheetnames:
        raise ValueError('This workbook was already reviewed; use the pre-review backup to replay corrections')
    sheets = {}
    for name in ("知识点总表", "完整条文", "来源核验"):
        sheet = workbook[name]
        columns = {c.value: c.column for c in sheet[1] if c.value}
        sheets[name] = (sheet, columns)
    sheet, columns = sheets["知识点总表"]
    rows = {sheet.cell(n, columns["code"]).value: n for n in range(2, sheet.max_row + 1)}
    verification, vc = sheets["来源核验"]
    verification_rows = {verification.cell(n, vc["code"]).value: n for n in range(2, verification.max_row + 1)}
    prior = json.loads(pending_report.read_text(encoding="utf-8"))
    pending = [item for item in prior["unresolved"] if item["sheet"] == "知识点总表"]
    if len(pending) != 33:
        raise ValueError("Expected the specific 33-record review batch")
    evidence, changes, cache, hashes = [], [], {}, {}

    def source(name):
        files = list(raw_dir.rglob(name))
        if len(files) != 1:
            raise ValueError(f"Source filename must be unique: {name}")
        path = files[0]
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        if name not in cache:
            cache[name] = docx_articles(path) if path.suffix == ".docx" else PdfEvidence(path)
        return cache[name]

    def set_value(name, row, key, value, code):
        target, cols = sheets[name]
        cell = target.cell(row, cols[key])
        if cell.value != value:
            changes.append({"sheet": name, "code": code, "field": key,
                            "before": cell.value, "after": value})
            cell.value = value

    # These quotes were damaged by discarded subsection labels or appended
    # chapter headings. Replace only these identified entries with actual text.
    full_article_codes = {
        "KP-INS-0347", "KP-BANK-0174", "KP-BANK-0193", "KP-BANK-0211",
        "KP-BANK-0229", "KP-BANK-0279", "KP-BANK-0288", "KP-BANK-0311",
        "KP-BANK-0358", "KP-BANK-0361", "KP-BANK-0398", "KP-BANK-0471",
        "KP-BANK-0487",
    }
    for item in pending:
        code = item["code"]
        row_number = rows[code]
        row = {key: sheet.cell(row_number, col).value for key, col in columns.items()}
        src = source(row["source_file"])
        label = row["article_no"]
        quote = row["quote_text"]
        method = "PDF条号限定后精确匹配"
        title, content = row["title"], row["content"]
        if isinstance(src, dict):
            actual = src[label]
            if compact(quote) not in compact(actual):
                raise ValueError(f"DOCX quote differs: {code}")
            if code == "KP-BANK-0653":
                quote = actual
                content = "根据《存款保险条例》第二条，在中国境内设立、吸收存款的商业银行、农村合作银行、农村信用合作社等银行业金融机构，应当投保存款保险。投保机构的境外分支机构和外国银行在中国境内设立的分支机构不适用该规定；中国与其他国家或地区另有存款保险安排的除外。"
            if code == "KP-BANK-0662":
                content = "根据《存款保险条例》第十一条，存款保险基金运用应遵循安全、流动、保值增值原则，限于存放在中国人民银行，投资政府债券、中央银行票据、信用等级较高的金融债券以及其他高等级债券，或者国务院批准的其他形式。"
            if code == "KP-BANK-0665":
                quote = actual
                content = "根据《存款保险条例》第二十一条，投保机构未依法及时、足额交纳保费的，由基金管理机构责令限期改正；逾期不改或情节严重的，予以记录并作为调整其适用费率的依据。基金管理机构可以公示主管人员和直接责任人员，还可以按日加收未交纳保费部分0.05%的滞纳金。"
            pages = (None, None)
            method = "DOCX条号与引文核对通过；无固定物理页码"
        else:
            if code in full_article_codes:
                quote = src.article_text(label)
                content = f"根据《{row['doc_title']}》{label}：\n" + quote.replace("本办法", f"《{row['doc_title']}》")
            if code == "KP-BANK-0362":
                quote = src.article_text(label).split("其中：", 1)[1]
                quote = "其中：" + quote
            pages = src.locate(quote, label)
            if not pages:
                raise ValueError(f"Corrected PDF quote not exact in its article: {code}")

        overrides = {
            "KP-SEC-0020": ("设立股份有限公司公开发行股票时，聘请保荐人的还需报送什么？",
                "根据《中华人民共和国证券法》第十一条，设立股份有限公司公开发行股票时，依照该法规定聘请保荐人的，还应当报送保荐人出具的发行保荐书。"),
            "KP-SEC-0032": ("申请公开发行公司债券时，聘请保荐人的还需报送什么？",
                "根据《中华人民共和国证券法》第十六条，申请公开发行公司债券时，依照该法规定聘请保荐人的，还应当报送保荐人出具的发行保荐书。"),
            "KP-BANK-0174": ("计算调整后表内外资产余额时，能否考虑信用风险缓释因素？", None),
            "KP-BANK-0193": ("权重法和内部评级法中的超额损失准备如何定义、计入二级资本？",
                "根据《商业银行资本管理办法》第三十四条，采用权重法时，超额损失准备指实际计提的损失准备超过损失准备最低要求的部分，可计入二级资本，但不超过信用风险加权资产的1.25%；最低要求由金融监管总局另行规定。采用内部评级法时，超额损失准备指实际计提的损失准备超过预期损失的部分，可计入二级资本，但不超过信用风险加权资产的0.6%。"),
            "KP-BANK-0211": ("附属公司少数股东核心一级资本可计入并表的限额如何确定？", None),
            "KP-BANK-0229": ("银行账簿资产管理产品的信用风险加权资产按哪个附件计量？", None),
            "KP-BANK-0279": ("商业银行各类表外项目的信用转换系数及例外条件是什么？", None),
            "KP-BANK-0288": ("合格质物质押风险暴露的风险权重最低为多少，有何例外？", None),
            "KP-BANK-0311": ("内部评级法下风险暴露的有效期限及短期例外如何确定？", None),
            "KP-BANK-0358": ("采用自身损失数据计算内部损失乘数需要满足什么条件？", None),
            "KP-BANK-0361": ("基本指标法如何计算商业银行操作风险资本要求？",
                "根据《商业银行资本管理办法》第一百二十三条，基本指标法操作风险资本要求为 K_BIA = [Σ(i=1…n)(GI_i × α)] / n。GI_i为近三年中每年正的总收入，n为近三年中总收入为正的年数，α为15%。即将正总收入年份的总收入分别乘15%后求和，再除以正总收入年份的年数。"),
            "KP-BANK-0362": ("基本指标法公式中的K_BIA、GI、n和α分别表示什么？",
                "根据《商业银行资本管理办法》第一百二十三条，K_BIA为按基本指标法计量的操作风险资本要求；GI为近三年中每年正的总收入；n为近三年中总收入为正的年数；α为15%。"),
            "KP-BANK-0433": ("最低利润留存比例要求可以由谁根据实际情况调整？",
                "根据《商业银行资本管理办法》第一百七十八条，国家金融监督管理总局有权根据实际情况调整该条所规定的最低利润留存比例要求。全球系统重要性银行的相应要求适用第一百八十一条。"),
            "KP-BANK-0458": ("全球系统重要性银行的最低利润留存比例要求可以由谁调整？",
                "根据《商业银行资本管理办法》第一百八十一条，国家金融监督管理总局有权根据实际情况调整全球系统重要性银行的最低利润留存比例要求。"),
            "KP-BANK-0471": ("商业银行第三支柱信息披露的频率和期限如何规定？", None),
            "KP-BANK-0489": ("2029年前第一档银行的附属机构，何时可以直接并表简化标准法结果？",
                "根据《商业银行资本管理办法》第二百条，2029年1月1日前，第一档商业银行计量并表资本充足率时，对满足市场风险简化标准法适用条件的附属机构，可以按照市场风险简化标准法的风险加权资产计量结果直接并表。"),
        }
        if code in overrides:
            title, replacement = overrides[code]
            if replacement is not None:
                content = replacement
        visual = code in {"KP-BANK-0361", "KP-BANK-0362"}
        if visual:
            method += "；PDF第42页公式及下标已可视复核（公式以等价文本表示）"
        for key, value in (("title", title), ("content", content), ("quote_text", quote), ("page_no", pages[0])):
            set_value("知识点总表", row_number, key, value, code)
        status = row["verify_status"]
        if status != "rejected":
            status = "passed"
        set_value("知识点总表", row_number, "verify_status", status, code)
        note = "passed" if status == "passed" else "原文已核对；保留原重复候选剔除决定，未发布。"
        if visual:
            note += "；第42页原图公式已核对。"
        set_value("知识点总表", row_number, "review_note", note, code)
        vn = verification_rows[code]
        for key, value in (("PDF起始页", pages[0]), ("PDF结束页", pages[1]), ("核验结论", method)):
            set_value("来源核验", vn, key, value, code)
        evidence.append({"code": code, "source_file": row["source_file"], "article_no": label,
                         "page_start": pages[0], "page_end": pages[1], "method": method,
                         "review_before": row["verify_status"], "review_after": status})

    # Repair the same extraction defects in the complete-article evidence sheet.
    articles, ac = sheets["完整条文"]
    article_resolved, article_pending = [], []
    for item in prior["unresolved"]:
        if item["sheet"] != "完整条文":
            continue
        row_number = int(item["code"].rsplit(":", 1)[1])
        row = {key: articles.cell(row_number, col).value for key, col in ac.items()}
        src = source(row["source_file"])
        label = row["article_no"]
        if isinstance(src, dict):
            actual = src.get(label)
            if not actual or compact(row["text"]) != compact(actual):
                article_pending.append(item)
                continue
            pages, method = (None, None), "DOCX条号原文已核对，无固定物理页码"
        else:
            actual = src.article_text(label)
            if label == "第一百二十三条" and row["doc_title"] == "商业银行资本管理办法":
                method = "第42页文字及原图公式已核对；公式见同条知识点等价转写"
            else:
                method = "按PDF条文边界复核，移除误并章节标题并恢复项序号"
            pages = src.locate(actual, label)
            if not pages:
                article_pending.append(item)
                continue
        for key, value in (("text", actual), ("page_no", pages[0]), ("page_end", pages[1]), ("review_note", method)):
            set_value("完整条文", row_number, key, value, item["code"])
        article_resolved.append({**item, "method": method, "page_start": pages[0], "page_end": pages[1]})

    # Another 57 capital records were kept doubted in the first audit solely
    # to preserve old decisions. Review their actual article and remove pasted
    # background rather than treating an exact quote as proof of extra claims.
    reviewed_codes = {record["code"] for record in evidence}
    short_titles = {
        'KP-BANK-0152': '未并表资本监管指标应覆盖哪些分支机构？',
        'KP-BANK-0162': '已控制的被投资金融机构在什么情况下可以不纳入并表？',
        'KP-BANK-0179': '系统重要性银行的附加资本要求如何适用和叠加？',
        'KP-BANK-0196': '计算资本充足率时，哪些项目应从核心一级资本全额扣除？',
        'KP-BANK-0219': '第一档和第二档银行采用权重法时适用哪些差异化规则？',
        'KP-BANK-0234': '境外主权和公共部门实体风险暴露如何按评级确定风险权重？',
        'KP-BANK-0243': '对其他商业银行风险暴露的风险权重及短期期限优惠如何确定？',
        'KP-BANK-0246': '第二档银行如何计量对投资级其他金融机构的风险暴露？',
        'KP-BANK-0255': '居住用房地产风险暴露如何按还款来源和贷款价值比确定风险权重？',
        'KP-BANK-0283': '信用卡未使用授信额度适用20%转换系数须满足哪些持续管理条件？',
        'KP-BANK-0285': '权重法下可以考虑哪些合格信用风险缓释工具？',
        'KP-BANK-0299': '内部评级法如何确定违约损失率？',
        'KP-BANK-0306': '内部评级法如何确定违约风险暴露？',
        'KP-BANK-0328': '内部模型法覆盖率至少为多少，不达标时如何处理？',
        'KP-BANK-0353': '业务指标（BI）由哪些部分构成？',
        'KP-BANK-0354': '业务指标各子项公式中的横线表示什么？',
        'KP-BANK-0369': '董事会对商业银行资本管理承担哪些职责？',
        'KP-BANK-0372': '采用资本计量高级方法时，高级管理层如何评估方法和工具？',
        'KP-BANK-0375': '采用资本计量高级方法时，相关部门还需履行哪些职责？',
        'KP-BANK-0378': '内部审计部门如何评估资本计量高级方法的有效性？',
        'KP-BANK-0381': '商业银行如何评估并管理各类重大风险？',
        'KP-BANK-0401': '资本充足率监督检查主要关注哪些内容？',
        'KP-BANK-0410': '资本充足率监督检查应遵循哪些程序？',
        'KP-BANK-0415': '书面申辩审查期间，银行是否仍须执行确定的监管资本要求？',
        'KP-BANK-0421': '操作风险管理和事件情况如何影响银行资本要求？',
        'KP-BANK-0426': '监管部门对第二类商业银行可以采取哪些措施？',
        'KP-BANK-0434': '监管部门对第四类商业银行可以采取哪些措施？',
        'KP-BANK-0435': '处置第四类商业银行时是否可以综合外部因素采取其他措施？',
        'KP-BANK-0459': '未按要求报送或披露资本监管信息可能受到哪些处理？',
        'KP-BANK-0468': '第三支柱信息披露能否与财务报告合并，如何供公众查询？',
        'KP-BANK-0473': '哪些非商业银行金融机构参照资本管理办法执行？',
        'KP-BANK-0493': '第二档银行计量并表资本充足率时可以采用哪些简化方式？',
    }
    capital = source('banking_商业银行资本管理办法.pdf')
    for row_number in range(2, sheet.max_row + 1):
        row = {key: sheet.cell(row_number, col).value for key, col in columns.items()}
        code = row['code']
        if code in reviewed_codes or row['doc_title'] != '商业银行资本管理办法' or row['verify_status'] != 'doubted':
            continue
        label, quote = row['article_no'], row['quote_text']
        actual = capital.article_text(label).split('1.国家金融监督管理总局发布', 1)[0]
        if compact(quote) not in compact(actual):
            raise ValueError(f'Capital quote is not inside its actual article: {code}')
        pages = capital.locate(quote, label)
        if not pages:
            raise ValueError(f'Capital quote location is not unique: {code}')
        content = f"根据《商业银行资本管理办法》{label}：\n" + actual.replace('本办法', '《商业银行资本管理办法》')
        method = 'PDF条号、跨页引文和正文核对通过；清除重复或误并的上下文'
        focused = None
        if code in {'KP-BANK-0146', 'KP-BANK-0180'}:
            focused = quote
        if code == 'KP-BANK-0192':
            focused = actual.split('1.', 1)[1].split('2.', 1)[0]
        if code == 'KP-BANK-0198':
            focused = '商业银行采用内部评级法计量信用风险加权资产的，损失准备缺口是指商业银行实际计提的损失准备低于预期损失的部分。'
        if code == 'KP-BANK-0246':
            focused = actual.split('第二档商业银行', 1)[1]
            focused = '第二档商业银行' + focused
        if code == 'KP-BANK-0283':
            focused = actual.split('（三）', 1)[1].split('（四）', 1)[0]
        if code == 'KP-BANK-0328':
            focused = actual.split('前款所称', 1)[0]
        if code == 'KP-BANK-0330':
            focused = actual.split('前款所称', 1)[1]
        if focused is not None:
            content = f"根据《商业银行资本管理办法》{label}：\n" + focused.replace('本办法', '《商业银行资本管理办法》')
        if code == 'KP-BANK-0167':
            content = '根据《商业银行资本管理办法》第十九条，资本充足率＝（总资本－对应资本扣除项）÷风险加权资产×100%；一级资本充足率＝（一级资本－对应资本扣除项）÷风险加权资产×100%；核心一级资本充足率＝（核心一级资本－对应资本扣除项）÷风险加权资产×100%。三项比例分别采用对应的资本及扣除项，分母均为风险加权资产。'
            method += '；第6页原图三项公式已可视核对'
        if code == 'KP-BANK-0353':
            content = '根据《商业银行资本管理办法》第一百一十八条，业务指标BI由利息、租赁和股利部分ILDC、服务部分SC以及金融部分FC组成，BI＝ILDC＋SC＋FC。各子项按该条公式计量，具体项目定义见附件18；本知识点说明BI构成，不替代各子项公式。'
        if code == 'KP-BANK-0354':
            content = '根据《商业银行资本管理办法》第一百一十八条，业务指标各子项公式中每个项目上方的横线表示近三年的算术平均值；各部分具体项目定义见附件18。'
        if code == 'KP-BANK-0435':
            content = '根据《商业银行资本管理办法》第一百七十九条，监管部门处置第四类商业银行时，在该条列明的监管措施之外，还将综合考虑外部因素，采取其他必要措施。'
        if code == 'KP-BANK-0498':
            content = f'根据《商业银行资本管理办法》第二百零六条：\n' + quote.replace('本办法', '《商业银行资本管理办法》')
        if not 10 <= len(content) <= 2000:
            raise ValueError(f'Reviewed content violates import limit: {code}')
        for key, value in (('content', content), ('title', short_titles.get(code, row['title'])),
                           ('verify_status', 'passed'), ('review_note', 'passed')):
            set_value('知识点总表', row_number, key, value, code)
        set_value('来源核验', verification_rows[code], '核验结论', method, code)
        evidence.append({'code': code, 'source_file': row['source_file'], 'article_no': label,
                         'page_start': pages[0], 'page_end': pages[1], 'method': method,
                         'review_before': 'doubted', 'review_after': 'passed'})

    # All rejected duplicates remain rejected, and nothing becomes published.
    for row_number in range(2, sheet.max_row + 1):
        if len(str(sheet.cell(row_number, columns["content"]).value or "")) > 2000:
            raise ValueError("Content exceeds import limit")
    for name in ('仍需版本确认', '本次复核', '同文候选复核'):
        if name in workbook:
            del workbook[name]
    remaining = workbook.create_sheet('仍需版本确认')
    remaining.append(['code', 'title', 'doc_title', 'article_no', '尚未确认的原因'])
    groups = defaultdict(list)
    for n in range(2, sheet.max_row + 1):
        row = {key: sheet.cell(n, col).value for key, col in columns.items()}
        groups[(row['doc_title'], compact(row['content']))].append(row)
        if row['verify_status'] == 'doubted':
            remaining.append([row['code'], row['title'], row['doc_title'], row['article_no'], row['review_note']])
    style_sheet(remaining)
    reviewed = workbook.create_sheet('本次复核')
    reviewed.append(['code', 'source_file', 'article_no', '起始页', '结束页', '核对方式', '原审核状态', '本次审核状态'])
    for item in evidence:
        reviewed.append([item[k] for k in ('code', 'source_file', 'article_no', 'page_start', 'page_end', 'method', 'review_before', 'review_after')])
    style_sheet(reviewed)
    duplicates = workbook.create_sheet('同文候选复核')
    duplicates.append(['组号', 'code', 'title', 'article_no', 'quote_text', '处理建议'])
    number = 0
    for group in groups.values():
        if len(group) < 2:
            continue
        number += 1
        quotes = {compact(row['quote_text']) for row in group}
        suggestion = '引文不同，保留候选；正文可按各自提问继续精简' if len(quotes) == len(group) else '原文引用也相同，结合适用条件判断是否合并'
        for row in group:
            duplicates.append([number, row['code'], row['title'], row['article_no'], row['quote_text'], suggestion])
    style_sheet(duplicates)
    annex = workbook['附件证据']
    annex_columns = {cell.value: cell.column for cell in annex[1] if cell.value}
    capital_row = next(n for n in range(2, sheet.max_row + 1)
                       if sheet.cell(n, columns['code']).value == 'KP-BANK-0167')
    capital_url = sheet.cell(capital_row, columns['source_url']).value
    for page, code, label in ((6, 'KP-BANK-0167', '第十九条'), (42, 'KP-BANK-0361', '第一百二十三条')):
        source_row = rows[code]
        record = {'doc_title': '商业银行资本管理办法', 'annex': label + '正文图形公式（等价文本转写）',
                  'text': sheet.cell(source_row, columns['content']).value,
                  'source_file': 'banking_商业银行资本管理办法.pdf',
                  'page_no': page, 'page_end': page, 'source_url': capital_url,
                  'review_note': '已对照原PDF图形公式及符号定义；此为等价公式转写，不声称PDF文字层完整提取。',
                  'source_batch': '原文复核2026-11-28'}
        annex.append([record.get(annex.cell(1, col).value) for col in range(1, annex.max_column + 1)])
        for cell in annex[annex.max_row]:
            cell.alignment = openpyxl.styles.Alignment(vertical='top', wrap_text=True)
    workbook.save(output)
    summary = {"input": str(xlsx), "output": str(output), "knowledge_points_reviewed": len(evidence),
               "input_sha256": hashlib.sha256(xlsx.read_bytes()).hexdigest(),
               "output_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
               "resolved": evidence, "complete_article_resolved": article_resolved,
               "complete_article_pending": article_pending, "source_sha256": hashes, "changes": changes,
               "remaining_version_review": remaining.max_row - 1,
               "same_content_candidate_groups": number,
               "publication_status_unchanged": True, "timeliness_unchanged": True, "database_writes": False}
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"reviewed": len(evidence), "complete_article_resolved": len(article_resolved),
                      "complete_article_pending": len(article_pending), "changes": len(changes),
                      "review_outcomes": dict(Counter(e["review_after"] for e in evidence))}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("xlsx", "raw-dir", "pending-report", "output", "report"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    complete(args.xlsx, args.raw_dir, args.pending_report, args.output, args.report)
