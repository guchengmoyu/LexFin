"""Shared article scoring for CLI and web evaluation, including merged chunks."""
import re


def _number(label):
    match = re.fullmatch(r"第([0-9]+|[零〇一二三四五六七八九十百千]+)条", label)
    if not match:
        return None
    digits = match[1]
    if digits.isdecimal():
        return int(digits)
    total = current = 0
    units = {"十": 10, "百": 100, "千": 1000}
    for ch in digits.replace("〇", "零"):
        if ch in units:
            total += (current or 1) * units[ch]
            current = 0
        else:
            current = "零一二三四五六七八九".index(ch)
    return total + current


def covers(actual, expected):
    actual, expected = ("".join((v or "").split()) for v in (actual, expected))
    if not expected or not actual:
        return False
    if actual == expected:
        return True
    bounds = re.split("[~～至]", actual)
    if len(bounds) > 2:
        return False
    lo, hi, target = map(_number, (bounds[0], bounds[-1], expected))
    return None not in (lo, hi, target) and lo <= target <= hi


def first_hit(items, title, article):
    return next((n for n, item in enumerate(items, 1)
                 if item["doc_title"] == title and covers(item["article_no"], article)), 0)
