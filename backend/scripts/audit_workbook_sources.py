"""Check workbook quotes against local PDFs without touching any database.

Only unique exact matches (after Unicode/whitespace normalization and removal
of page numbers in page margins) can correct page fields. Review/publication
decisions are preserved. Always write a separate output workbook.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import unicodedata

import fitz
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill


def compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")))


def page_lines(page, repeated=()):
    """Keep body numbers/table cells; drop only page-number lines in margins."""
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"])
            x0, y0, x1, y1 = line["bbox"]
            margin = y1 < page.rect.height * .15 or y0 > page.rect.height * .82
            page_label = bool(re.fullmatch(r"\s*[-—–－]\s*\d+\s*[-—–－]\s*", text))
            centered_footer = (y0 > page.rect.height * .9 and
                               abs((x0 + x1) / 2 - page.rect.width / 2) < page.rect.width * .1 and
                               text.strip() == str(page.number + 1))
            if margin and (page_label or centered_footer or compact(text) in repeated):
                continue
            lines.append(text)
    return lines


def page_body(page, repeated=()):
    return compact("\n".join(page_lines(page, repeated)))


class PdfEvidence:
    def __init__(self, path):
        with fitz.open(path) as pdf:
            occurrences = Counter()
            for page in pdf:
                marginal = set()
                for block in page.get_text("dict")["blocks"]:
                    for line in block.get("lines", []):
                        text = compact("".join(span["text"] for span in line["spans"]))
                        _, y0, _, y1 = line["bbox"]
                        if text and len(text) <= 40 and (y1 < page.rect.height * .15 or y0 > page.rect.height * .82):
                            marginal.add(text)
                occurrences.update(marginal)
            repeated = {text for text, count in occurrences.items() if count >= max(2, len(pdf) * .6)}
            line_pages = [page_lines(page, repeated) for page in pdf]
            self.pages = [compact("\n".join(lines)) for lines in line_pages]
        # Retain source punctuation for evidence excerpts; normalized positions
        # map back to these characters when a human corrects a damaged quote.
        self.original_text = re.sub(r"\s+", "", "".join("".join(lines) for lines in line_pages))
        self.original_positions = []
        for index, char in enumerate(self.original_text):
            self.original_positions.extend([index] * len(compact(char)))
        self.text = "".join(self.pages)
        self.ends = []
        offset = 0
        for page in self.pages:
            offset += len(page)
            self.ends.append(offset)

        headings = []
        offset = 0
        for lines in line_pages:
            for line in lines:
                normalized = compact(line)
                match = re.match(r"^(第[零〇一二三四五六七八九十百千\d]+[条章节])(.*)$", normalized)
                # A sentence beginning with a reference, e.g. 第181条。, is
                # not an article heading. Never use it to scope a citation.
                reference_suffix = bool(match and re.match(
                    r"^(?:第[零〇一二三四五六七八九十百千\d]+[款项]|规定|所称|至)", match.group(2)
                ))
                if match and not reference_suffix and not match.group(2).startswith(("。", ",", "、", ";", ":")):
                    headings.append((offset, match.group(1)))
                offset += len(normalized)
        self.article_ranges = defaultdict(list)
        for index, (start, label) in enumerate(headings):
            if label.endswith("条"):
                end = headings[index + 1][0] if index + 1 < len(headings) else len(self.text)
                self.article_ranges[label].append((start, end))

    def locate(self, quote, article=None):
        quote = compact(quote)
        if not quote:
            return None
        start = self.text.find(quote)
        if start < 0:
            return None
        if self.text.find(quote, start + 1) >= 0:
            # Repeated wording can be verified only if the actual article
            # heading makes one occurrence unique. A page guess is not enough.
            matches = []
            for left, right in getattr(self, "article_ranges", {}).get(compact(article), []):
                position = self.text.find(quote, left, right)
                if position >= 0 and self.text.find(quote, position + 1, right) < 0:
                    matches.append(position)
            if len(matches) != 1:
                return None
            start = matches[0]
        return (bisect_right(self.ends, start) + 1,
                bisect_right(self.ends, start + len(quote) - 1) + 1)

    def article_text(self, label):
        ranges = self.article_ranges.get(compact(label), [])
        if len(ranges) != 1:
            raise ValueError(f"Article heading is not unique: {label}")
        start, end = ranges[0]
        start += len(compact(label))
        return self.original_text[self.original_positions[start]:self.original_positions[end - 1] + 1]


def style_sheet(sheet):
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
    for column in sheet.columns:
        sheet.column_dimensions[column[0].column_letter].width = 26
        for cell in column:
            cell.alignment = Alignment(vertical="top", wrap_text=True)


def audit(xlsx, raw_dir, output, report_path):
    if xlsx.resolve() == output.resolve():
        raise ValueError("Output must differ from the input workbook")
    workbook = openpyxl.load_workbook(xlsx)
    files = defaultdict(list)
    for path in raw_dir.rglob("*"):
        if path.is_file() and not path.name.startswith("~"):
            files[path.name].append(path)
    cache = {}
    changes, evidence, unresolved, rows_by_code = [], [], [], {}

    def pdf_for(name):
        name = str(name or "")
        candidates = files.get(name, [])
        if Path(name).suffix.lower() == ".docx":
            candidates = files.get(str(Path(name).with_suffix(".pdf")), [])
        if len(candidates) != 1 or candidates[0].suffix.lower() != ".pdf":
            return None, None
        path = candidates[0]
        if path not in cache:
            cache[path] = PdfEvidence(path)
        return path, cache[path]

    for sheet_name, text_field in (("知识点总表", "quote_text"), ("完整条文", "text")):
        sheet = workbook[sheet_name]
        columns = {cell.value: cell.column for cell in sheet[1] if cell.value}
        for row_number in range(2, sheet.max_row + 1):
            row = {key: sheet.cell(row_number, col).value for key, col in columns.items()}
            code = row.get("code") or f"{row.get('doc_title')}:{row.get('article_no')}:{row_number}"
            path, pdf = pdf_for(row.get("source_file"))
            located = pdf.locate(row.get(text_field), row.get("article_no")) if pdf else None
            if sheet_name == "知识点总表":
                rows_by_code[code] = row
                evidence.append([code, row.get("doc_title"), row.get("article_no"),
                                 path.name if path else row.get("source_file"),
                                 *(located or (None, None)),
                                 "原文唯一匹配（仅规范空白、全半角并排除重复页眉页脚）" if located else
                                 "DOCX无固定物理页码" if str(row.get("source_file")).endswith(".docx") and not pdf else
                                 "引文无唯一精确匹配，保留原值待核对"])
            if not located:
                unresolved.append({"sheet": sheet_name, "code": code, "file": row.get("source_file")})
                continue

            def update(field, value):
                old = row.get(field)
                if old == value:
                    return
                sheet.cell(row_number, columns[field], value)
                changes.append({"sheet": sheet_name, "code": code, "field": field,
                                "before": old, "after": value})

            update("page_no", located[0])
            if "page_end" in columns:
                update("page_end", located[1])
            if row.get("source_file") != path.name:
                update("source_file", path.name)
            note = str(row.get("review_note") or "")
            if "PDF文字层未能逐字定位" in note or "原始PDF缺失" in note:
                note = f"原始PDF第{located[0]}—{located[1]}页引文已唯一定位；原审核和发布状态保留。"
                if row.get("verify_status") == "rejected":
                    note += "解释机关条款暂不纳入核心知识点。"
                update("review_note", note)
            if code == "KP-SEC-0429" and len(str(row.get("content") or "")) > 2000:
                # Preserve all ten penalty cases; omit repeated whole articles
                # appended as background. The original quote stays untouched.
                content = f"根据《{row['doc_title']}》{row['article_no']}：\n" + str(row["quote_text"]).replace("本办法", f"《{row['doc_title']}》")
                if not 10 <= len(content) <= 2000:
                    raise ValueError("Condensed content still violates the import limit")
                update("content", content)

    for name in ("来源核验", "同文候选复核"):
        if name in workbook:
            del workbook[name]
    sheet = workbook.create_sheet("来源核验")
    sheet.append(["code", "doc_title", "article_no", "source_file", "PDF起始页", "PDF结束页", "核验结论"])
    for row in evidence:
        sheet.append(row)
    style_sheet(sheet)
    groups = defaultdict(list)
    for code, row in rows_by_code.items():
        groups[(row.get("doc_title"), compact(row.get("content")))].append(code)
    duplicates = workbook.create_sheet("同文候选复核")
    duplicates.append(["组号", "code", "title", "article_no", "quote_text", "处理建议"])
    number = 0
    for codes in groups.values():
        if len(codes) < 2:
            continue
        number += 1
        quotes = {compact(rows_by_code[code].get("quote_text")) for code in codes}
        decision = "引文不同，保留各知识点；正文应按各自提问进一步精简" if len(quotes) == len(codes) else "引文也重复，需比较提问角度后决定是否合并"
        for code in codes:
            row = rows_by_code[code]
            duplicates.append([number, code, row.get("title"), row.get("article_no"), row.get("quote_text"), decision])
    style_sheet(duplicates)
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)
    summary = {"input": str(xlsx), "output": str(output), "knowledge_points": len(rows_by_code),
               "unique_pdf_quote_matches": sum(row[4] is not None for row in evidence),
               "same_content_groups": number, "changes": changes, "unresolved": unresolved,
               "review_and_publication_status_unchanged": True, "database_writes": False}
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: len(v) if isinstance(v, list) else v for k, v in summary.items()}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xlsx", type=Path, required=True)
    parser.add_argument("--raw-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    audit(args.xlsx, args.raw_dir, args.output, args.report)
