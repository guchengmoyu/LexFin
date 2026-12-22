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
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree as ET

import httpx
from loguru import logger

from app.core.config import settings

GOOGLE_NEWS = (
    "https://news.google.com/rss/search?q="
    + quote("(金融监管 OR 金融制度 OR 金融新规 OR 货币政策 OR 资本市场 改革) when:7d")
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
    "google_news": "全网新闻搜索",
    "sina_finance": "新浪财经",
    "chinanews": "中国新闻网",
}
OFFICIAL_SOURCES = {"pbc", "gov_cn"}
CATEGORY_LABELS = {"policy": "制度 / 监管", "market": "市场资讯"}
REGION_LABELS = {"domestic": "国内", "overseas": "海外"}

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
    cat = category or ("policy" if source_key in OFFICIAL_SOURCES else "market")
    if category is None and source_key not in OFFICIAL_SOURCES and POLICY_RE.search(text):
        cat = "policy"
    if source_key == "google_news" and not publisher:
        publisher = "网络媒体"
    publisher = publisher or label
    region = _classify_region(title, summary, source_key, publisher)
    return {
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
        "region": region,
        "region_label": REGION_LABELS[region],
        "published_at": published_at.strftime("%Y-%m-%d %H:%M"),
        "published_ts": int(published_at.timestamp()),
    }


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
            loaded = [dict(x) for x in items if isinstance(x, dict) and x.get("url")]
            # 旧快照可能没有地域字段：加载时补齐，并统一按最新规则重新标注。
            for item in loaded:
                region = _classify_region(
                    str(item.get("title") or ""),
                    str(item.get("summary") or ""),
                    str(item.get("source_key") or ""),
                    str(item.get("publisher") or ""),
                )
                item["region"] = region
                item["region_label"] = REGION_LABELS[region]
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
        for item in self._items:
            if item.get("category") in counts:
                counts[item["category"]] += 1
            region = item.get("region") or _classify_region(
                str(item.get("title") or ""),
                str(item.get("summary") or ""),
                str(item.get("source_key") or ""),
                str(item.get("publisher") or ""),
            )
            if region in region_counts:
                region_counts[region] += 1
        return {
            "items": [dict(x) for x in self._items],
            "total": len(self._items),
            "updated_at": _fmt_local(self._last_success),
            "last_attempt_at": _fmt_local(self._last_attempt),
            "next_refresh_at": next_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "refresh_interval_minutes": max(settings.news_refresh_interval_minutes, 1),
            "last_error": self._last_error,
            "sources": [dict(x) for x in self._source_status],
            "categories": [
                {"key": "all", "label": "全部", "count": len(self._items)},
                {"key": "policy", "label": "制度 / 监管", "count": counts["policy"]},
                {"key": "market", "label": "市场资讯", "count": counts["market"]},
            ],
            "regions": [
                {"key": "all", "label": "全部地区", "count": len(self._items)},
                {"key": "domestic", "label": "国内", "count": region_counts["domestic"]},
                {"key": "overseas", "label": "海外", "count": region_counts["overseas"]},
            ],
            "notice": "资讯自动汇总自公开网络；地区按新闻主体所在市场自动标注，仅供参考。请点击标题查看原文，不作为制度问答引用依据。",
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
