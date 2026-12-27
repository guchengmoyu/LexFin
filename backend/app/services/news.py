"""近期金融资讯聚合（公开网络源 → 内存快照 + 磁盘缓存）。

定位：给用户一个「近期金融消息 / 制度变更线索」入口，不写入制度知识库，
不作为 QA 的引用依据。后台任务每 15 分钟刷新；手动刷新复用同一服务。
所有源都失败时保留上一次成功快照，不让单源故障拖垮整个页面。
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import re
import time
from collections import Counter
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Optional, Sequence
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree as ET

import httpx
from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import ErrorCode
from app.core.exceptions import BizError

GOOGLE_NEWS = (
    "https://news.google.com/rss/search?q="
    + quote("(金融监管 OR 金融制度 OR 金融新规 OR 货币政策 OR 资本市场 改革) when:7d")
    + "&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
)
NFRA_CSRC_RSS = (
    "https://news.google.com/rss/search?q="
    + quote("(国家金融监督管理总局 OR 金融监管总局 OR 中国证监会 OR 证监会) (办法 OR 条例 OR 修订 OR 征求意见 OR 罚单 OR 处罚) when:14d")
    + "&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
)
PBOC_NEWS = "https://www.pbc.gov.cn/goutongjiaoliu/113456/113469/index.html"
GOV_POLICY = "https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json"
SINA_ROLL = "https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=2516&num=20&page=1"
CHINANEWS_RSS = "https://www.chinanews.com.cn/rss/finance.xml"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 LexFinNews/1.0"
)

SOURCE_LABELS = {
    "pbc": "中国人民银行",
    "gov_cn": "中国政府网",
    "nfra_csrc": "监管定向聚合",
    "google_news": "全网新闻搜索",
    "sina_finance": "新浪财经",
    "chinanews": "中国新闻网",
}
OFFICIAL_SOURCES = {"pbc", "gov_cn"}
CATEGORY_LABELS = {"policy": "制度 / 监管", "market": "市场资讯"}
REGION_LABELS = {"domestic": "国内", "overseas": "海外"}
SECTOR_LABELS = {
    "banking": "银行",
    "securities": "证券",
    "insurance": "保险",
    "macro": "综合宏观",
}
SIGNAL_LABELS = {
    "revision": "制度变动",
    "penalty": "行政处罚",
    "policy": "监管政策",
    "market": "市场动态",
}

# 地域口径：以新闻主体所在市场/地区为准（中国大陆为国内，港澳台及国际市场为海外）。
# 规则仅用于资讯分区，不进入知识库；标题命中优先，其次摘要，最后参考发布媒体。
DOMESTIC_HINTS_RE = re.compile(
    r"中国|我国|国内|内地|大陆|境内|全国|A股|沪深|上证|深证|创业板|科创板|北交所|上交所|深交所|"
    r"央行|中国人民银行|证监会|中证监|金融监管总局|金融监督管理总局|国务院|国资委|财政部|商务部|"
    r"发改委|中财办|中央汇金|外汇局|人民币|"
    r"北京|上海|天津|重庆|河北|山西|辽宁|吉林|黑龙江|江苏|浙江|安徽|福建|江西|山东|河南|湖北|湖南|"
    r"广东|海南|四川|贵州|云南|陕西|甘肃|青海|内蒙古|广西|西藏|宁夏|新疆|"
    r"工商银行|建设银行|农业银行|中国银行|交通银行|邮储银行|招商银行|中信银行|兴业银行|浦发银行|"
    r"民生银行|光大银行|华夏银行|广发银行|贵州茅台|宁德时代|比亚迪|腾讯|阿里巴巴|百度|京东|拼多多|"
    r"小米|华为|中兴|中国移动|中国联通|中国电信|中石油|中石化|中海油|国家电网|南方电网|上汽|一汽|"
    r"东风汽车|万科|中国平安|中国人寿|中国人保|中金公司|中信证券|华泰证券|招商证券|海通证券|国泰君安"
)
OVERSEAS_HINTS_RE = re.compile(
    r"美国|美联储|美股|美债|美元|欧洲|欧盟|欧元|欧债|欧股|英国|德国|法国|意大利|西班牙|荷兰|瑞士|"
    r"日本|日元|日经|韩国|韩元|朝鲜|印度|印尼|印度尼西亚|越南|泰国|新加坡|马来西亚|菲律宾|澳大利亚|"
    r"澳洲|新西兰|俄罗斯|乌克兰|以色列|伊朗|沙特|阿联酋|土耳其|巴西|墨西哥|阿根廷|加拿大|南非|"
    r"香港|港股|恒生|澳门|台湾|台股|海外|全球|国际市场|离岸|纽约|华尔街|纳斯达克|纽交所|标普500|"
    r"道琼斯|富时|欧洲央行|日本央行|英国央行|英格兰银行|澳洲联储|加拿大央行|韩国央行|印度央行|"
    r"俄罗斯央行|瑞士央行|美国证券交易委员会|国际货币基金组织|世界银行|经合组织|世界贸易组织|"
    r"英伟达|OpenAI|Anthropic|Nvidia|Apple|苹果公司|特斯拉|微软|谷歌|Alphabet|亚马逊|Amazon|Meta|"
    r"耐克|Nike|好市多|Costco|SpaceX|波音|英特尔|高通|台积电|三星|索尼|丰田|本田|大众|宝马|奔驰|"
    r"摩根大通|摩根士丹利|高盛|花旗|美国银行|富国银行|贝莱德|桥水|伯克希尔|巴菲特|马斯克|黄仁勋|"
    r"沃尔玛|可口可乐|星巴克|迪士尼|奈飞|Netflix|瑞银|德意志银行|渣打|汇丰|巴克莱|黑石|"
    r"泽连斯基|特朗普|拜登|普京|马克龙"
)
OVERSEAS_PUBLISHER_RE = re.compile(
    r"环球市场播报|CEO Economy|旅日侨网|美通社|亚洲日报|亚洲经济|아시아경제|韩联社|联合早报|日经|"
    r"日本经济新闻|彭博|Bloomberg|路透|Reuters|CNBC|华尔街日报|纽约时报|FT中文网|BBC|CNN|"
    r"Yahoo Finance|MarketWatch|Barron's|Seeking Alpha|Benzinga|Forbes|福布斯|Nikkei|"
    r"Korea Herald|Korea JoongAng Daily|The Korea Economic Daily",
    re.I,
)
FOREIGN_SCRIPT_RE = re.compile(r"[\uac00-\ud7af\u3040-\u30ff\u0400-\u04ff]")

FINANCE_RE = re.compile(
    r"金融|银行|证券|保险|期货|资本|基金|货币|利率|汇率|债券|股票|股市|A股|港股|美股|"
    r"上市|退市|监管|罚单|处罚|理财|信贷|贷款|融资|投资|支付|央行|证监会|金融监管总局|"
    r"外汇|信托|资产|养老金|IPO|并购|重组|降息|加息|外资|跨境|人民币|数字货币|金融科技"
)
POLICY_RE = re.compile(
    r"监管|条例|办法|规定|通知|公告|政策|指引|准则|规则|修订|修正|立法|征求意见|"
    r"施行|实施|准入|改革|试点|处罚|罚单|备案|许可|白皮书|标准|意见|决定|规划"
)
PENALTY_RE = re.compile(
    r"罚单|罚款|行政处罚|警示函|监管函|责令改正|市场禁入|吊销|通报批评|没收违法所得|立案调查|违规.*罚"
)
REVISION_RE = re.compile(
    r"修订|修正|废止|征求意见|正式施行|公开征求|新规|印发.{0,18}(?:办法|条例|规定|指引|通知)|"
    r"发布.{0,18}(?:办法|条例|规定|指引|规则)|(?:办法|条例|规则|指引).{0,8}(?:施行|实施|修订|废止)"
)
BANKING_RE = re.compile(
    r"银行|信贷|贷款|存款|LPR|LCR|流动性覆盖率|资本充足率|不良贷款|拨备|银行业|理财子公司|"
    r"银行理财|表外|同业|大额风险暴露|反洗钱|支付机构|消费金融|农商行|城商行|股份行|国有大行"
)
SECURITIES_RE = re.compile(
    r"证券|股市|A股|港股|美股|上交所|深交所|北交所|证监会|中证监|基金|私募|公募|债券|IPO|"
    r"退市|并购重组|上市公司|内幕交易|信息披露|融资融券|券商|期货|衍生品|科创板|创业板|适当性"
)
INSURANCE_RE = re.compile(
    r"保险|险资|保费|偿付能力|偿二代|寿险|财险|人身险|财产险|再保险|理赔|投保|承保|"
    r"保险代理|保险经纪|互联网保险|健康险|养老险|车险|万能险|分红险|精算"
)
BOOK_TITLE_RE = re.compile(r"《([^《》]{4,40})》")
DOC_PREFIX_RE = re.compile(
    r"^(?:中华人民共和国|国家金融监督管理总局|中国银行保险监督管理委员会|中国证券监督管理委员会|中国人民银行|银保监会|证监会)"
)
HOT_WORD_STOP = {
    "金融", "市场", "公司", "中国", "我国", "发布", "推进", "加强", "关于", "持续", "进一步",
    "开展", "表示", "指出", "印发", "工作", "发展", "服务", "机构", "行业", "经济", "全国",
    "要求", "明确", "推动", "支持", "提升", "优化", "完善", "促进", "相关", "重点", "最新",
    "消息", "今日", "今年", "日前", "近期", "记者", "新闻", "报道", "公告", "通知", "部门",
}
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
TAG_RE = re.compile(r"<[^>]+>")

_FETCH_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/rss+xml, application/json, text/html;q=0.9, */*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.5",
}


class SourceUnavailable(RuntimeError):
    """单个公开源暂不可用；只影响该源，不影响其它源。"""


def _clean_text(value: Any, limit: int = 500) -> str:
    text = html.unescape(TAG_RE.sub(" ", str(value or "")))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _normalize_url(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
        return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, "", ""))
    except Exception:  # noqa: BLE001
        return url.strip()


def _url_key(url: str) -> str:
    return hashlib.sha1(_normalize_url(url).encode("utf-8")).hexdigest()[:16]


def _title_key(title: str) -> str:
    base = re.sub(r"[\s\W_]+", "", title, flags=re.UNICODE).lower()
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:20]


def _classify_region(title: str, summary: str, source_key: str, publisher: str = "") -> str:
    """把资讯归为国内/海外，供页面分区筛选（基于主体地区，非发布地）。"""
    if source_key in OFFICIAL_SOURCES:
        return "domestic"
    if FOREIGN_SCRIPT_RE.search(f"{title} {publisher}"):
        return "overseas"
    text = f"{title} {summary}"
    domestic_hits = len(DOMESTIC_HINTS_RE.findall(text))
    overseas_hits = len(OVERSEAS_HINTS_RE.findall(text))
    if domestic_hits > overseas_hits:
        return "domestic"
    if overseas_hits > domestic_hits:
        return "overseas"
    if OVERSEAS_PUBLISHER_RE.search(publisher or ""):
        return "overseas"
    return "domestic"


def _classify_sector(title: str, summary: str) -> str:
    """按银行/证券/保险/综合宏观自动归类业务条线，与知识库三大分类对齐。"""
    text = f"{title} {title} {summary}"  # 标题双倍权重
    scores = {
        "banking": len(BANKING_RE.findall(text)),
        "securities": len(SECURITIES_RE.findall(text)),
        "insurance": len(INSURANCE_RE.findall(text)),
    }
    best_sector, best_score = max(scores.items(), key=lambda kv: kv[1])
    return best_sector if best_score > 0 else "macro"


def _classify_signal(title: str, summary: str, category: str) -> tuple[str, bool]:
    """识别监管变动与行政处罚信号，辅助知识库时效维护。"""
    text = f"{title} {summary}"
    if PENALTY_RE.search(text):
        return "penalty", True
    if REVISION_RE.search(text):
        return "revision", True
    if category == "policy":
        return "policy", False
    return "market", False


def _enrich_item_tags(item: dict) -> dict:
    """补齐/刷新单条资讯的地域、业务条线、信号类型标签（兼容旧磁盘快照）。"""
    title = str(item.get("title") or "")
    summary = str(item.get("summary") or "")
    source_key = str(item.get("source_key") or "")
    publisher = str(item.get("publisher") or "")
    category = str(item.get("category") or "market")

    region = _classify_region(title, summary, source_key, publisher)
    sector = _classify_sector(title, summary)
    signal_type, is_change = _classify_signal(title, summary, category)

    item["region"] = region
    item["region_label"] = REGION_LABELS[region]
    item["sector"] = sector
    item["sector_label"] = SECTOR_LABELS[sector]
    item["signal_type"] = signal_type
    item["signal_label"] = SIGNAL_LABELS[signal_type]
    item["is_regulation_change"] = is_change
    return item


def _item(
    title: str,
    url: str,
    source_key: str,
    published_at: datetime,
    summary: str = "",
    publisher: Optional[str] = None,
    category: Optional[str] = None,
) -> dict:
    title = _clean_text(title, 180)
    summary = _clean_text(summary, 320)
    label = SOURCE_LABELS[source_key]
    text = f"{title} {summary}"
    cat = category or ("policy" if source_key in OFFICIAL_SOURCES or source_key == "nfra_csrc" else "market")
    if category is None and source_key not in OFFICIAL_SOURCES and POLICY_RE.search(text):
        cat = "policy"
    if source_key in {"google_news", "nfra_csrc"} and not publisher:
        publisher = "监管动态" if source_key == "nfra_csrc" else "网络媒体"
    publisher = publisher or label
    row = {
        "id": _url_key(url),
        "title": title,
        "summary": summary,
        "url": url,
        "source_key": source_key,
        "source_name": label,
        "publisher": publisher,
        "is_official": source_key in OFFICIAL_SOURCES,
        "category": cat,
        "category_label": CATEGORY_LABELS.get(cat, cat),
        "published_at": published_at.strftime("%Y-%m-%d %H:%M"),
        "published_ts": int(published_at.timestamp()),
    }
    return _enrich_item_tags(row)


def _rss_items(raw: bytes) -> list[ET.Element]:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise SourceUnavailable("RSS 解析失败") from exc
    return list(root.findall(".//item"))


def _rss_date(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt
    except (TypeError, ValueError):
        return None


def _fetch_google_news(client: httpx.Client) -> list[dict]:
    resp = client.get(GOOGLE_NEWS)
    if resp.status_code == 429:
        raise SourceUnavailable("搜索源暂时限流（429）")
    if resp.status_code >= 400:
        raise SourceUnavailable(f"HTTP {resp.status_code}")
    rows = []
    for node in _rss_items(resp.content):
        title = _clean_text(node.findtext("title"))
        link = (node.findtext("link") or "").strip()
        published = _rss_date(node.findtext("pubDate"))
        if not title or not link or not published or len(CJK_RE.findall(title)) < 4:
            continue
        publisher = _clean_text(node.findtext("source"))
        if publisher and title.endswith(f" - {publisher}"):
            title = title[: -(len(publisher) + 3)].strip()
        rows.append(
            _item(
                title,
                link,
                "google_news",
                published,
                _clean_text(node.findtext("description"), 200),
                publisher=publisher or None,
            )
        )
    return rows


def _fetch_nfra_csrc(client: httpx.Client) -> list[dict]:
    """面向国家金融监督管理总局 / 证监会的定向监管资讯聚合源。"""
    resp = client.get(NFRA_CSRC_RSS)
    if resp.status_code == 429:
        raise SourceUnavailable("定向监管源暂时限流（429）")
    if resp.status_code >= 400:
        raise SourceUnavailable(f"HTTP {resp.status_code}")
    rows = []
    for node in _rss_items(resp.content):
        title = _clean_text(node.findtext("title"))
        link = (node.findtext("link") or "").strip()
        published = _rss_date(node.findtext("pubDate"))
        if not title or not link or not published or len(CJK_RE.findall(title)) < 4:
            continue
        publisher = _clean_text(node.findtext("source"))
        if publisher and title.endswith(f" - {publisher}"):
            title = title[: -(len(publisher) + 3)].strip()
        rows.append(
            _item(
                title,
                link,
                "nfra_csrc",
                published,
                _clean_text(node.findtext("description"), 220),
                publisher=publisher or "监管动态",
                category="policy",
            )
        )
    return rows


def _fetch_pbc(client: httpx.Client) -> list[dict]:
    resp = client.get(PBOC_NEWS)
    if resp.status_code >= 400:
        raise SourceUnavailable(f"HTTP {resp.status_code}")
    raw = resp.content.decode("utf-8", "replace")
    rows = []
    seen = set()
    for href, inner in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', raw, re.S):
        title = _clean_text(inner)
        match = re.search(r"/(20\d{12}|20\d{8})\d*/index\.html", href)
        if not match or len(title) < 4:
            continue
        stamp = match.group(1)
        try:
            dt = datetime.strptime(stamp, "%Y%m%d%H%M%S" if len(stamp) == 14 else "%Y%m%d")
        except ValueError:
            continue
        url = urljoin("https://www.pbc.gov.cn", href)
        if url in seen:
            continue
        seen.add(url)
        rows.append(_item(title, url, "pbc", dt, publisher="中国人民银行"))
    if not rows:
        raise SourceUnavailable("页面结构变化，未解析到新闻")
    return rows


def _fetch_gov_policy(client: httpx.Client) -> list[dict]:
    resp = client.get(GOV_POLICY)
    if resp.status_code >= 400:
        raise SourceUnavailable(f"HTTP {resp.status_code}")
    rows = []
    # 该 JSON 以列表形式返回，正文可能带 BOM；用 json.loads 处理。
    try:
        data = json.loads(resp.content.decode("utf-8-sig"))
    except Exception as exc:  # noqa: BLE001
        raise SourceUnavailable("政策列表解析失败") from exc
    for row in data or []:
        title = _clean_text(row.get("TITLE"))
        if not title or not FINANCE_RE.search(title):
            continue
        value = str(row.get("DOCRELPUBTIME") or "").strip()
        try:
            dt = datetime.strptime(value[:10], "%Y-%m-%d")
        except ValueError:
            continue
        url = urljoin("https://www.gov.cn", str(row.get("URL") or ""))
        if not url.startswith("http"):
            continue
        rows.append(
            _item(
                title,
                url,
                "gov_cn",
                dt,
                _clean_text(row.get("SUB_TITLE"), 200),
                publisher="中国政府网",
            )
        )
    return rows


def _fetch_sina(client: httpx.Client) -> list[dict]:
    resp = client.get(SINA_ROLL, headers={"Referer": "https://finance.sina.com.cn/"})
    if resp.status_code >= 400:
        raise SourceUnavailable(f"HTTP {resp.status_code}")
    try:
        data = resp.json().get("result", {}).get("data") or []
    except Exception as exc:  # noqa: BLE001
        raise SourceUnavailable("滚动新闻解析失败") from exc
    rows = []
    for raw in data:
        title = _clean_text(raw.get("title"))
        url = str(raw.get("url") or "").strip()
        if not title or not url:
            continue
        try:
            dt = datetime.fromtimestamp(int(raw.get("ctime") or 0))
        except (TypeError, ValueError, OSError):
            continue
        rows.append(
            _item(
                title,
                url,
                "sina_finance",
                dt,
                raw.get("intro") or raw.get("summary") or "",
                publisher=_clean_text(raw.get("media_name"), 30) or "新浪财经",
            )
        )
    if not rows:
        raise SourceUnavailable("滚动新闻无有效条目")
    return rows


def _fetch_chinanews(client: httpx.Client) -> list[dict]:
    resp = client.get(CHINANEWS_RSS)
    if resp.status_code >= 400:
        raise SourceUnavailable(f"HTTP {resp.status_code}")
    rows = []
    for node in _rss_items(resp.content):
        title = _clean_text(node.findtext("title"))
        url = (node.findtext("link") or "").strip()
        published = _rss_date(node.findtext("pubDate"))
        summary = _clean_text(node.findtext("description"), 200)
        if not title or not url or not published:
            continue
        if not FINANCE_RE.search(f"{title} {summary}"):
            continue
        rows.append(_item(title, url, "chinanews", published, summary, publisher="中国新闻网"))
    return rows


def _dedupe(items: list[dict]) -> list[dict]:
    """按 URL/标题去重；官方源先于聚合搜索，重复时保留先出现的官方条目。"""
    seen_url: set[str] = set()
    seen_title: set[str] = set()
    out = []
    for item in items:
        url_key = _url_key(item["url"])
        title_key = _title_key(item["title"])
        if url_key in seen_url or title_key in seen_title:
            continue
        seen_url.add(url_key)
        seen_title.add(title_key)
        out.append(item)
    out.sort(key=lambda x: x["published_ts"], reverse=True)
    return out


def _format_now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class NewsService:
    """线程/协程安全的资讯快照管理。所有网络 I/O 在工作线程执行，不阻塞事件循环。"""

    def __init__(self, cache_path: Optional[Path] = None) -> None:
        self._cache_path = cache_path
        self._lock: Optional[asyncio.Lock] = None
        self._items: list[dict] = []
        self._last_attempt: Optional[datetime] = None
        self._last_success: Optional[datetime] = None
        self._last_error: Optional[str] = None
        self._source_status: list[dict] = []
        self._loaded_cache = False

    def _get_lock(self) -> asyncio.Lock:
        # asyncio.Lock 绑定当前事件循环；避免 import 时创建后跨 loop 使用时出错。
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    def _path(self) -> Path:
        if self._cache_path is not None:
            return self._cache_path
        return Path(settings.cache_dir) / "finance_news.json"

    def _load_cache(self) -> None:
        if self._loaded_cache:
            return
        self._loaded_cache = True
        path = self._path()
        try:
            if not path.exists():
                return
            raw = json.loads(path.read_text(encoding="utf-8"))
            items = raw.get("items") if isinstance(raw, dict) else None
            if not isinstance(items, list):
                return
            loaded = [_enrich_item_tags(dict(x)) for x in items if isinstance(x, dict) and x.get("url")]
            self._items = loaded
            self._last_success = _parse_local(raw.get("last_success_at"))
            self._last_attempt = _parse_local(raw.get("last_attempt_at"))
            self._source_status = raw.get("source_status") or []
        except Exception as exc:  # noqa: BLE001 - 缓存损坏不能阻塞页面
            logger.warning("金融资讯缓存读取失败（忽略）: {}", exc)

    def _save_cache(self) -> None:
        path = self._path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "items": self._items,
                "last_success_at": _fmt_local(self._last_success),
                "last_attempt_at": _fmt_local(self._last_attempt),
                "source_status": self._source_status,
            }
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("金融资讯缓存写入失败（不影响内存结果）: {}", exc)

    def _fetch_blocking(self) -> tuple[list[dict], list[dict], Optional[str]]:
        statuses: list[dict] = []
        all_rows: list[dict] = []
        errors: list[str] = []
        fetchers = [
            ("pbc", "中国人民银行", _fetch_pbc),
            ("gov_cn", "中国政府网", _fetch_gov_policy),
            ("nfra_csrc", "监管定向聚合", _fetch_nfra_csrc),
            ("google_news", "全网新闻搜索", _fetch_google_news),
            ("sina_finance", "新浪财经", _fetch_sina),
            ("chinanews", "中国新闻网", _fetch_chinanews),
        ]
        timeout = max(settings.news_http_timeout_s, 3)
        # 单源失败不影响其它源；最多串行等待约 5×12s，放在线程中不会卡事件循环。
        with httpx.Client(timeout=timeout, follow_redirects=True, headers=_FETCH_HEADERS) as client:
            for key, label, fetcher in fetchers:
                try:
                    rows = fetcher(client)
                    statuses.append({"key": key, "name": label, "ok": True, "count": len(rows), "error": None})
                    all_rows.extend(rows)
                except Exception as exc:  # noqa: BLE001
                    message = str(exc)[:160] or exc.__class__.__name__
                    statuses.append({"key": key, "name": label, "ok": False, "count": 0, "error": message})
                    errors.append(f"{label}: {message}")
                    logger.warning("金融资讯源 {} 刷新失败: {}", key, message)
        items = self._filter_recent(_dedupe(all_rows))
        statuses = self._refresh_status_counts(statuses, items)
        return items, statuses, ("；".join(errors) if not items and errors else None)

    @staticmethod
    def _refresh_status_counts(statuses: list[dict], items: list[dict]) -> list[dict]:
        keys = {x.get("source_key") for x in items}
        for status in statuses:
            if status.get("ok") and status.get("key") not in keys:
                status["count"] = 0
        return statuses

    @staticmethod
    def _filter_recent(items: list[dict]) -> list[dict]:
        cutoff = time.time() - max(settings.news_max_age_days, 1) * 86400
        recent = [x for x in items if int(x.get("published_ts") or 0) >= cutoff]
        return recent[: max(settings.news_max_items, 1)]

    async def refresh(self, force: bool = False) -> dict:
        self._load_cache()
        lock = self._get_lock()
        async with lock:
            now_dt = datetime.now()
            if not force and self._last_attempt is not None:
                age = (now_dt - self._last_attempt).total_seconds()
                if age < max(settings.news_refresh_interval_minutes, 1) * 60:
                    return self.snapshot()
            try:
                items, statuses, error = await asyncio.to_thread(self._fetch_blocking)
                self._source_status = statuses
                if items:
                    self._items = items
                    self._last_success = now_dt
                    self._last_error = error
                else:
                    self._last_error = error or "暂时无法从公开资讯源获取内容，请稍后重试"
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self._last_error = f"资讯刷新失败：{str(exc)[:120]}"
                logger.warning("金融资讯刷新异常: {}", exc)
            # 抓取结束后再记尝试时间：并发同到期请求会在锁上等待，
            # 而不是在首个刷新尚未完成时读到空快照。
            self._last_attempt = datetime.now()
            self._save_cache()
            return self.snapshot()

    async def get_feed(self) -> dict:
        self._load_cache()
        interval = max(settings.news_refresh_interval_minutes, 1) * 60
        due = self._last_attempt is None or (datetime.now() - self._last_attempt).total_seconds() >= interval
        if due:
            # 不强制：多个请求同时到达时，后来者在锁内看到刚刚刷新过会直接返回。
            return await self.refresh(force=False)
        return self.snapshot()

    def snapshot(self) -> dict:
        self._load_cache()
        interval = max(settings.news_refresh_interval_minutes, 1) * 60
        next_dt = (self._last_attempt + timedelta(seconds=interval)) if self._last_attempt else datetime.now()
        counts = {"policy": 0, "market": 0}
        region_counts = {"domestic": 0, "overseas": 0}
        sector_counts = {"banking": 0, "securities": 0, "insurance": 0, "macro": 0}
        signal_counts = {"revision": 0, "penalty": 0, "policy": 0, "market": 0}
        change_count = 0
        out_items: list[dict] = []
        for raw in self._items:
            item = _enrich_item_tags(dict(raw))
            out_items.append(item)
            if item.get("category") in counts:
                counts[item["category"]] += 1
            if item.get("region") in region_counts:
                region_counts[item["region"]] += 1
            if item.get("sector") in sector_counts:
                sector_counts[item["sector"]] += 1
            if item.get("signal_type") in signal_counts:
                signal_counts[item["signal_type"]] += 1
            if item.get("is_regulation_change"):
                change_count += 1
        return {
            "items": out_items,
            "total": len(out_items),
            "updated_at": _fmt_local(self._last_success),
            "last_attempt_at": _fmt_local(self._last_attempt),
            "next_refresh_at": next_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "refresh_interval_minutes": max(settings.news_refresh_interval_minutes, 1),
            "last_error": self._last_error,
            "sources": [dict(x) for x in self._source_status],
            "categories": [
                {"key": "all", "label": "全部", "count": len(out_items)},
                {"key": "policy", "label": "制度 / 监管", "count": counts["policy"]},
                {"key": "market", "label": "市场资讯", "count": counts["market"]},
            ],
            "regions": [
                {"key": "all", "label": "全部地区", "count": len(out_items)},
                {"key": "domestic", "label": "国内", "count": region_counts["domestic"]},
                {"key": "overseas", "label": "海外", "count": region_counts["overseas"]},
            ],
            "sectors": [
                {"key": "all", "label": "全部条线", "count": len(out_items)},
                {"key": "banking", "label": "银行", "count": sector_counts["banking"]},
                {"key": "securities", "label": "证券", "count": sector_counts["securities"]},
                {"key": "insurance", "label": "保险", "count": sector_counts["insurance"]},
                {"key": "macro", "label": "综合宏观", "count": sector_counts["macro"]},
            ],
            "signals": [
                {"key": "all", "label": "全部信号", "count": len(out_items)},
                {"key": "change", "label": "制度变动 / 罚单", "count": change_count},
                {"key": "revision", "label": "制度变动", "count": signal_counts["revision"]},
                {"key": "penalty", "label": "行政处罚", "count": signal_counts["penalty"]},
            ],
            "notice": "资讯自动汇总自公开网络，结合本地知识库提供现行条文对照与制度变动线索，仅供参考；原文权威口径请以监管官网为准。",
        }

    # ================================================================ 情报联动能力
    def find_item(self, news_id: str, db: Optional[Session] = None) -> Optional[dict]:
        """在当前资讯快照（及用户收藏表兜底）中按 news_id 查找资讯。"""
        self._load_cache()
        for raw in self._items:
            if raw.get("id") == news_id:
                return _enrich_item_tags(dict(raw))
        if db is not None:
            from app.models.news_favorite import NewsFavorite

            fav = db.scalar(select(NewsFavorite).where(NewsFavorite.news_id == news_id).limit(1))
            if fav is not None:
                return _enrich_item_tags(
                    {
                        "id": fav.news_id,
                        "title": fav.title,
                        "summary": fav.summary or "",
                        "url": fav.url,
                        "source_key": fav.source_key or "",
                        "source_name": fav.source_name or "",
                        "publisher": fav.publisher or fav.source_name or "",
                        "is_official": bool(fav.is_official),
                        "category": fav.category or "market",
                        "category_label": fav.category_label or "市场资讯",
                        "region": fav.region or "domestic",
                        "region_label": fav.region_label or "国内",
                        "published_at": fav.published_at or "",
                        "published_ts": int(fav.published_ts or 0),
                    }
                )
        return None

    @staticmethod
    def match_documents(db: Session, items: Sequence[dict]) -> dict[str, list[dict]]:
        """制度变更雷达：检测资讯是否提及知识库中已收录的法规文档。"""
        from app.models.document import Document

        docs = db.execute(
            select(Document.id, Document.title, Document.kb_id, Document.timeliness, Document.category)
            .where(Document.status == "ready")
        ).all()
        if not docs or not items:
            return {}

        indexed_docs: list[tuple[int, str, int, str, str, str]] = []
        for doc_id, title, kb_id, timeliness, category in docs:
            t = (title or "").strip()
            if len(t) < 4:
                continue
            core = DOC_PREFIX_RE.sub("", t).strip("《》 ")
            indexed_docs.append((int(doc_id), t, int(kb_id), timeliness or "unknown", category or "", core))

        matched: dict[str, list[dict]] = {}
        for item in items:
            title = str(item.get("title") or "")
            summary = str(item.get("summary") or "")
            text = f"{title} {summary}"
            book_titles = BOOK_TITLE_RE.findall(text)
            # 仅对监管/变动类资讯或显式含《书名号》的资讯做库内文档匹配，避免普通市场新闻误报
            if not book_titles and not item.get("is_regulation_change") and item.get("category") != "policy":
                continue

            hits: list[dict] = []
            seen_ids: set[int] = set()
            for doc_id, doc_title, kb_id, timeliness, category, core in indexed_docs:
                is_hit = False
                if doc_title in text or (len(core) >= 6 and core in text):
                    is_hit = True
                elif book_titles:
                    for bt in book_titles:
                        bt_core = DOC_PREFIX_RE.sub("", bt).strip()
                        if len(bt_core) >= 5 and (bt_core in doc_title or (len(core) >= 5 and core in bt_core)):
                            is_hit = True
                            break
                if is_hit and doc_id not in seen_ids:
                    seen_ids.add(doc_id)
                    hits.append(
                        {
                            "document_id": doc_id,
                            "title": doc_title,
                            "kb_id": kb_id,
                            "timeliness": timeliness,
                            "category": category,
                        }
                    )
                    if len(hits) >= 3:
                        break
            if hits:
                matched[str(item["id"])] = hits
        return matched

    @staticmethod
    def extract_hot_keywords(items: Sequence[dict], top_n: int = 10) -> list[dict]:
        """提取当前资讯池的高频监管与市场热词（点击可联动筛选）。"""
        counter: Counter[str] = Counter()
        try:
            import jieba
        except ImportError:  # pragma: no cover
            jieba = None  # type: ignore

        for item in items:
            text = f"{item.get('title') or ''} {item.get('summary') or ''}"
            if jieba is not None:
                words = set(w.strip() for w in jieba.cut(text))
            else:
                words = set(re.findall(r"[\u4e00-\u9fff]{2,6}|[A-Za-z]{2,8}", text))
            for w in words:
                if len(w) < 2 or len(w) > 8:
                    continue
                if w in HOT_WORD_STOP or w.isdigit():
                    continue
                if not CJK_RE.search(w) and w.upper() not in {"LPR", "LCR", "IPO", "ETF", "REITS", "MLF"}:
                    continue
                counter[w] += 1

        return [{"word": w, "count": int(c)} for w, c in counter.most_common(top_n) if c >= 2]

    def _briefing_cache_path(self) -> Path:
        base = self._path().parent
        return base / "finance_news_briefing.json"

    def _analysis_cache_path(self) -> Path:
        base = self._path().parent
        return base / "finance_news_analysis.json"

    async def get_briefing(self, db: Optional[Session] = None, *, force: bool = False) -> dict:
        """顶部「AI 今日监管速览」与热词（按批次指纹缓存，超时自动降级规则简报）。"""
        snap = await self.get_feed()
        items = snap.get("items") or []
        hot_keywords = self.extract_hot_keywords(items, top_n=10)
        if not items:
            return {
                "summary": "暂未抓取到近期金融资讯，点击右上角「立即刷新」获取最新动态。",
                "highlights": [],
                "hot_keywords": [],
                "change_count": 0,
                "generated_at": _format_now(),
                "source": "empty",
            }

        top_items = items[:24]
        digest = hashlib.sha1(
            "|".join(str(x.get("id") or "") for x in top_items).encode("utf-8")
        ).hexdigest()[:16]
        change_count = sum(1 for x in items if x.get("is_regulation_change"))

        cache_path = self._briefing_cache_path()
        if not force and cache_path.exists():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and cached.get("digest") == digest:
                    cached["hot_keywords"] = hot_keywords
                    cached["change_count"] = change_count
                    return cached
            except Exception:
                pass

        result = await self._build_briefing_with_llm(top_items)
        if result is None:
            result = self._build_rule_briefing(top_items)
            source = "rule"
        else:
            source = "llm"

        payload = {
            "digest": digest,
            "summary": result["summary"],
            "highlights": result["highlights"],
            "hot_keywords": hot_keywords,
            "change_count": change_count,
            "generated_at": _format_now(),
            "source": source,
        }
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(cache_path)
        except Exception as exc:  # pragma: no cover
            logger.debug("资讯简报缓存写入跳过: {}", exc)
        return payload

    @staticmethod
    def _build_rule_briefing(items: Sequence[dict]) -> dict:
        """无 LLM 或超时时的确定性规则简报。"""
        ranked = sorted(
            items,
            key=lambda x: (
                0 if x.get("is_regulation_change") else (1 if x.get("is_official") else 2),
                -int(x.get("published_ts") or 0),
            ),
        )
        picks = ranked[:4]
        policy_n = sum(1 for x in items if x.get("category") == "policy")
        change_n = sum(1 for x in items if x.get("is_regulation_change"))
        summary = (
            f"近期共聚合 {len(items)} 条重点金融动态，其中监管制度相关 {policy_n} 条、"
            f"涉及修订/新规/行政处罚的强变动信号 {change_n} 条，建议重点关注下方标红的制度变更动态并对照库内现行条文。"
        )
        highlights = [
            {
                "news_id": p["id"],
                "headline": p["title"],
                "tag": p.get("signal_label") or p.get("category_label") or "重点关注",
                "sector_label": p.get("sector_label") or "综合宏观",
                "takeaway": (p.get("summary") or p["title"])[:90],
            }
            for p in picks
        ]
        return {"summary": summary, "highlights": highlights}

    @staticmethod
    async def _build_briefing_with_llm(items: Sequence[dict]) -> Optional[dict]:
        """调用 LLM 提炼近期金融监管速览；失败或 FakeLLM 返回 None 降级规则简报。"""
        from app.rag import llm as llm_factory

        llm = llm_factory.get_llm()
        if isinstance(llm, llm_factory.FakeLLM) or getattr(llm, "ainvoke", None) is None:
            return None

        by_id = {str(x["id"]): x for x in items}
        lines = []
        for idx, it in enumerate(items[:18], start=1):
            lines.append(
                f"{idx}. [id={it['id']}][{it.get('sector_label')}/{it.get('signal_label')}] "
                f"{it['title']}（{it.get('published_at')}）"
            )
        prompt = (
            "你是金融合规情报主编。请基于以下近期金融资讯，提炼一份精简的「今日监管速览」。\n"
            "【资讯列表】\n" + "\n".join(lines) + "\n\n"
            "【输出要求】严格输出 JSON 对象，不含任何多余解释或 Markdown 之外文字：\n"
            '{"summary": "2~3句总览近期最核心的监管与市场趋势（80~140字）", '
            '"highlights": [{"news_id": "必须取自列表中的 id", "headline": "精简标题（≤26字）", '
            '"tag": "制度变动|行政处罚|监管政策|市场焦点", "takeaway": "一句话合规关注点（≤45字）"}]}\n'
            "highlights 选 3~4 条最有合规/业务价值的动态，优先选制度变动与行政处罚。"
        )
        try:
            raw = await asyncio.wait_for(llm.ainvoke(prompt, temperature=0.3, max_tokens=500), timeout=8.0)
            text = str(getattr(raw, "content", raw) or "").strip()
            fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.I)
            if fence:
                text = fence.group(1).strip()
            obj_match = re.search(r"\{[\s\S]*\}", text)
            if not obj_match:
                return None
            data = json.loads(obj_match.group(0))
            summary = str(data.get("summary") or "").strip()
            raw_hl = data.get("highlights") or []
            if not summary or not isinstance(raw_hl, list):
                return None
            highlights = []
            for h in raw_hl[:4]:
                if not isinstance(h, dict):
                    continue
                nid = str(h.get("news_id") or "").strip()
                if nid not in by_id:
                    continue
                src = by_id[nid]
                highlights.append(
                    {
                        "news_id": nid,
                        "headline": str(h.get("headline") or src["title"])[:40],
                        "tag": str(h.get("tag") or src.get("signal_label") or "重点关注")[:12],
                        "sector_label": src.get("sector_label") or "综合宏观",
                        "takeaway": str(h.get("takeaway") or src.get("summary") or src["title"])[:90],
                    }
                )
            if not highlights:
                return None
            return {"summary": summary[:260], "highlights": highlights}
        except Exception as exc:  # pragma: no cover - 降级规则简报
            logger.debug("AI 监管简报生成降级规则版: {}", exc)
            return None

    async def analyze_item(
        self, db: Session, news_id: str, *, force: bool = False
    ) -> dict:
        """资讯 × RAG 深度联动：关联现行条文 + 30 秒站内速读 + 合规对照 + 推荐追问。"""
        from app.rag import cache as answer_cache
        from app.rag.query_rewriter import analyze as analyze_query
        from app.rag.retriever.hybrid_retriever import hybrid_retriever

        item = self.find_item(news_id, db=db)
        if item is None:
            raise BizError(ErrorCode.NOT_FOUND, "未找到该金融资讯，可能已过期刷新")

        try:
            fp = answer_cache.index_fingerprint(db)
        except Exception:
            fp = "nofp"
        cache_key = f"{news_id}:{fp}"
        cache_path = self._analysis_cache_path()
        cache_store: dict[str, dict] = {}
        if cache_path.exists():
            try:
                loaded = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cache_store = loaded
            except Exception:
                cache_store = {}
        if not force and cache_key in cache_store:
            return cache_store[cache_key]

        # 1) 库内受影响文档检测
        matched_docs = self.match_documents(db, [item]).get(news_id, [])

        # 2) 复用混合检索器召回知识库中现行相关条文（异常不阻断解读）
        query_text = f"{item['title']} {(item.get('summary') or '')[:100]}".strip()
        related_articles: list[dict] = []
        try:
            q_info = analyze_query(query_text)
            sector = item.get("sector")
            categories = [sector] if sector in {"banking", "securities", "insurance"} else None
            retrieved = await hybrid_retriever.retrieve_multi(
                db, [q_info], mode="hybrid", categories=categories, top_k=5
            )
            if not retrieved and categories:
                retrieved = await hybrid_retriever.retrieve_multi(
                    db, [q_info], mode="hybrid", top_k=5
                )
            for it in retrieved[:5]:
                related_articles.append(
                    {
                        "source_type": it.source_type,
                        "source_id": it.source_id,
                        "document_id": it.document_id,
                        "knowledge_point_id": it.source_id if it.source_type == "knowledge_point" else None,
                        "doc_title": it.doc_title or it.title or "制度条文",
                        "doc_no": it.doc_no,
                        "article_no": it.article_no,
                        "page_no": it.page_no,
                        "timeliness": it.timeliness or "unknown",
                        "category": it.category,
                        "snippet": (it.raw_content or it.content or "")[:240],
                    }
                )
        except Exception as exc:  # pragma: no cover - 检索故障时降级纯资讯速读
            logger.debug("资讯关联条文检索跳过: {}", exc)

        # 3) LLM 结构化合规速读 + 现行条文对照（超时/FakeLLM 自动降级）
        ai_part = await self._analyze_item_with_llm(item, related_articles, matched_docs)
        if ai_part is None:
            ai_part = self._analyze_item_rule_fallback(item, related_articles)
            analysis_source = "rule"
        else:
            analysis_source = "llm"

        result = {
            "news_id": news_id,
            "item": item,
            "matched_docs": matched_docs,
            "related_articles": related_articles,
            "key_points": ai_part["key_points"],
            "compliance_impact": ai_part["compliance_impact"],
            "suggested_questions": ai_part["suggested_questions"],
            "source": analysis_source,
            "generated_at": _format_now(),
        }

        cache_store[cache_key] = result
        # 保留最近 80 条分析缓存
        if len(cache_store) > 80:
            for k in list(cache_store.keys())[:-80]:
                cache_store.pop(k, None)
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(cache_store, ensure_ascii=False), encoding="utf-8")
            tmp.replace(cache_path)
        except Exception as exc:  # pragma: no cover
            logger.debug("资讯解读缓存写入跳过: {}", exc)
        return result

    @staticmethod
    def _analyze_item_rule_fallback(item: dict, related_articles: Sequence[dict]) -> dict:
        title = item["title"]
        summary = (item.get("summary") or "").strip()
        points = [f"动态主题：{title}"]
        if summary and summary != title:
            points.append(f"内容摘要：{summary[:120]}")
        points.append(
            f"条线归属：{item.get('sector_label') or '综合宏观'} · {item.get('signal_label') or '金融动态'}（来源：{item.get('publisher') or item.get('source_name')}）"
        )
        if related_articles:
            doc_names = "、".join(
                dict.fromkeys(f"《{a['doc_title']}》" for a in related_articles[:3] if a.get("doc_title"))
            )
            impact = (
                f"已在本地制度知识库中为您匹配到 {len(related_articles)} 条相关现行依据（涉及 {doc_names}）。"
                "建议核对下方条文的具体适用条件、比例指标与时效状态，评估是否涉及现行合规口径变动。"
            )
        else:
            impact = "当前本地制度知识库中未检索到高度重合的现行条文，建议关注监管原文并评估是否需要将该新规补充入库。"
        questions = [
            f"结合现行监管制度，“{title[:26]}”涉及哪些核心合规要求？",
            f"关于{item.get('sector_label') or '金融'}领域与“{title[:18]}”相关的现行规定及处罚标准是什么？",
        ]
        return {
            "key_points": points[:3],
            "compliance_impact": impact,
            "suggested_questions": questions,
        }

    @staticmethod
    async def _analyze_item_with_llm(
        item: dict, related_articles: Sequence[dict], matched_docs: Sequence[dict]
    ) -> Optional[dict]:
        from app.rag import llm as llm_factory

        llm = llm_factory.get_llm()
        if isinstance(llm, llm_factory.FakeLLM) or getattr(llm, "ainvoke", None) is None:
            return None

        art_lines = []
        for idx, a in enumerate(related_articles[:4], start=1):
            art_lines.append(
                f"[{idx}] 《{a['doc_title']}》{a.get('article_no') or ''}（时效：{a.get('timeliness')}）：{a.get('snippet', '')[:160]}"
            )
        art_block = "\n".join(art_lines) if art_lines else "（本地知识库暂未召回直接关联条文）"
        doc_block = (
            "、".join(f"《{d['title']}》" for d in matched_docs)
            if matched_docs
            else "无"
        )

        prompt = (
            "你是金融制度合规顾问。请结合这条最新金融资讯与本地制度知识库召回的现行条文，生成一份站内 30 秒速读与合规对照。\n"
            f"【资讯标题】{item['title']}\n"
            f"【资讯摘要】{item.get('summary') or '（无摘要）'}\n"
            f"【条线与信号】{item.get('sector_label')} / {item.get('signal_label')} / {item.get('publisher')}\n"
            f"【可能影响的库内文档】{doc_block}\n"
            f"【库内关联现行条文】\n{art_block}\n\n"
            "【严格输出 JSON 对象，不要输出任何额外解释】：\n"
            '{"key_points": ["要点1（≤40字）", "要点2（≤40字）", "要点3（≤40字）"], '
            '"compliance_impact": "2~3句合规对照分析：说明这条资讯与库内现行制度的关联、实务关注点或是否需核查条文修订（≤160字）", '
            '"suggested_questions": ["紧扣本资讯可向制度知识库提问的问题1？", "问题2？", "问题3？"]}\n'
            "要求：严禁编造未出现的具体数字或条号；suggested_questions 每条 12~32 字，以问号结尾。"
        )
        try:
            raw = await asyncio.wait_for(llm.ainvoke(prompt, temperature=0.3, max_tokens=520), timeout=10.0)
            text = str(getattr(raw, "content", raw) or "").strip()
            fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.I)
            if fence:
                text = fence.group(1).strip()
            obj_match = re.search(r"\{[\s\S]*\}", text)
            if not obj_match:
                return None
            data = json.loads(obj_match.group(0))
            key_points = [str(x).strip() for x in (data.get("key_points") or []) if str(x).strip()][:3]
            impact = str(data.get("compliance_impact") or "").strip()
            sugs = [str(x).strip() for x in (data.get("suggested_questions") or []) if str(x).strip()][:3]
            if not key_points or not impact:
                return None
            return {
                "key_points": key_points,
                "compliance_impact": impact[:320],
                "suggested_questions": sugs,
            }
        except Exception as exc:  # pragma: no cover
            logger.debug("AI 资讯合规解读降级规则版: {}", exc)
            return None

    async def create_draft_kp(self, db: Session, user, news_id: str) -> dict:
        """编辑/管理员将监管资讯一键转为对应业务条线的知识点草稿（status=draft）。"""
        from app.models.knowledge_base import KnowledgeBase
        from app.services.knowledge_point import knowledge_point_service

        item = self.find_item(news_id, db=db)
        if item is None:
            raise BizError(ErrorCode.NOT_FOUND, "未找到该金融资讯")

        sector = item.get("sector")
        kb = None
        if sector in {"banking", "securities", "insurance"}:
            kb = db.scalar(select(KnowledgeBase).where(KnowledgeBase.category == sector).limit(1))
        if kb is None:
            kb = db.scalar(select(KnowledgeBase).order_by(KnowledgeBase.id.asc()).limit(1))
        if kb is None:
            raise BizError(ErrorCode.NOT_FOUND, "当前系统尚无可用知识库，请先创建知识库")

        # 复用已缓存的 AI 速读要点（若有），否则直接用资讯摘要
        extra_lines: list[str] = []
        cache_path = self._analysis_cache_path()
        if cache_path.exists():
            try:
                store = json.loads(cache_path.read_text(encoding="utf-8"))
                for k, v in (store.items() if isinstance(store, dict) else []):
                    if k.startswith(f"{news_id}:") and isinstance(v, dict):
                        pts = v.get("key_points") or []
                        if pts:
                            extra_lines.append("【核心要点】\n" + "\n".join(f"- {p}" for p in pts))
                        if v.get("compliance_impact"):
                            extra_lines.append(f"【合规关注】\n{v['compliance_impact']}")
                        break
            except Exception:
                pass

        body_parts = [f"【资讯来源】{item.get('publisher') or item.get('source_name')}（{item.get('published_at') or ''}）"]
        if item.get("summary"):
            body_parts.append(f"【资讯摘要】\n{item['summary']}")
        body_parts.extend(extra_lines)
        body_parts.append(f"【原文链接】{item['url']}")
        content = "\n\n".join(body_parts)

        kp = knowledge_point_service.create(
            db,
            {
                "kb_id": kb.id,
                "title": item["title"][:280],
                "content": content,
                "category": kb.category,
                "issuing_authority": (item.get("publisher") or item.get("source_name") or "")[:100],
                "timeliness": "unknown",
                "keywords": f"{item.get('sector_label') or ''},{item.get('signal_label') or ''}".strip(","),
                "difficulty": 2,
                "status": "draft",
            },
            user,
        )
        return {
            "knowledge_point_id": kp["id"],
            "code": kp.get("code"),
            "title": kp["title"],
            "kb_id": kb.id,
            "kb_name": kb.name,
            "status": kp.get("status"),
        }


def _fmt_local(value: Optional[datetime]) -> Optional[str]:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else None


def _parse_local(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


news_service = NewsService()


async def news_scheduler_loop() -> None:
    """启动后立即抓一次，之后按配置间隔刷新；持久缓存让重启无需等首轮结果。"""
    while True:
        try:
            await news_service.refresh(force=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("金融资讯后台刷新失败: {}", exc)
        await asyncio.sleep(max(settings.news_refresh_interval_minutes, 1) * 60)
