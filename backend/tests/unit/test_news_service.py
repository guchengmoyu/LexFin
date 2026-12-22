"""近期金融资讯：解析、去重、缓存与多请求合并刷新。"""
import json
from datetime import datetime, timedelta

from app.services import news as news_module
from app.services.news import (
    CHINANEWS_RSS,
    GOOGLE_NEWS,
    GOV_POLICY,
    PBOC_NEWS,
    SINA_ROLL,
    NewsService,
    _classify_region,
    _dedupe,
    _fetch_chinanews,
    _fetch_google_news,
    _fetch_gov_policy,
    _fetch_pbc,
    _fetch_sina,
    _item,
)
from app.api.v1.news import _filter


class FakeResponse:
    def __init__(self, body="", payload=None, status_code=200):
        self.content = body.encode("utf-8") if isinstance(body, str) else body
        self._payload = payload
        self.status_code = status_code
        if payload is not None:
            self.content = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def json(self):
        return self._payload


class FakeClient:
    def __init__(self, mapping):
        self.mapping = mapping

    def get(self, url, **_kwargs):
        return self.mapping[url]


def test_rss_fetchers_extract_finance_news_and_ignore_noise():
    rss = """<?xml version="1.0"?><rss><channel><item>
      <title>金融监管总局发布银行保险新规 - 某媒体</title>
      <link>https://example.com/a</link><pubDate>Tue, 22 Dec 2026 01:30:00 GMT</pubDate>
      <description><![CDATA[<p>新规明确 <b>银行</b> 风险管理要求</p>]]></description>
      <source>某媒体</source></item></channel></rss>"""
    rows = _fetch_google_news(FakeClient({GOOGLE_NEWS: FakeResponse(rss)}))
    assert len(rows) == 1
    assert rows[0]["title"] == "金融监管总局发布银行保险新规"
    assert rows[0]["url"] == "https://example.com/a"
    assert rows[0]["summary"] == "新规明确 银行 风险管理要求"
    assert rows[0]["category"] == "policy"  # “金融监管总局/新规”优先归入制度监管

    china_rss = """<rss><channel><item><title>央行开展逆回购操作</title>
      <link>https://www.chinanews.com.cn/finance/a.shtml</link>
      <pubDate>Tue, 22 Dec 2026 02:00:00 GMT</pubDate><description>保持流动性充裕</description></item>
      <item><title>冬季旅游推荐</title><link>https://example.com/travel</link>
      <pubDate>Tue, 22 Dec 2026 02:00:00 GMT</pubDate><description>风景很美</description></item>
      </channel></rss>"""
    rows = _fetch_chinanews(FakeClient({CHINANEWS_RSS: FakeResponse(china_rss)}))
    assert [row["title"] for row in rows] == ["央行开展逆回购操作"]
    assert rows[0]["source_key"] == "chinanews"


def test_official_and_roll_fetchers():
    html = (
        '<a href="/goutongjiaoliu/113456/113469/20261222093000/index.html">'
        '中国人民银行发布金融稳定报告</a>'
        '<a href="/about.html">关于我们</a>'
    )
    rows = _fetch_pbc(FakeClient({PBOC_NEWS: FakeResponse(html)}))
    assert len(rows) == 1
    assert rows[0]["published_at"] == "2026-12-22 09:30"
    assert rows[0]["url"] == "https://www.pbc.gov.cn/goutongjiaoliu/113456/113469/20261222093000/index.html"

    policy = [
        {"TITLE": "金融监管总局发布银行监管新规", "DOCRELPUBTIME": "2026-12-22 09:00:00",
         "URL": "./content_1.htm", "SUB_TITLE": "加强风险管理"},
        {"TITLE": "全国农业丰收", "DOCRELPUBTIME": "2026-12-22 09:00:00",
         "URL": "./content_2.htm", "SUB_TITLE": "粮食生产"},
    ]
    rows = _fetch_gov_policy(FakeClient({GOV_POLICY: FakeResponse(payload=policy)}))
    assert len(rows) == 1
    assert rows[0]["source_key"] == "gov_cn"
    assert rows[0]["category"] == "policy"
    assert rows[0]["is_official"] is True

    sina_payload = {"result": {"data": [
        {"title": "沪深两市成交额回升", "url": "https://finance.sina.com.cn/a.shtml",
         "ctime": int(datetime(2026, 12, 22, 9, 0).timestamp()), "intro": "市场动态", "media_name": "新浪财经"},
    ]}}
    rows = _fetch_sina(FakeClient({SINA_ROLL: FakeResponse(payload=sina_payload)}))
    assert len(rows) == 1
    assert rows[0]["title"] == "沪深两市成交额回升"
    assert rows[0]["category"] == "market"


def test_dedupe_keeps_official_first_and_filters_stale():
    now = int(datetime.now().timestamp())
    a = _item("同一监管新规", "https://gov.cn/a?utm_source=x", "gov_cn", datetime.now(), "官方")
    b = _item("同一监管新规！", "https://news.example.com/b", "sina_finance", datetime.now(), "转载")
    c = _item("市场消息", "https://news.example.com/c", "sina_finance", datetime.now(), "不同标题")
    old = _item("很久以前", "https://news.example.com/old", "sina_finance", datetime.now() - timedelta(days=40), "旧")

    kept = _dedupe([a, b, c])
    assert [row["source_key"] for row in kept][0] == "gov_cn"
    assert len(kept) == 2
    assert old not in NewsService._filter_recent([old])
    assert [row["title"] for row in NewsService._filter_recent([old, a, c])][0] in {"同一监管新规", "市场消息"}


def test_snapshot_cache_single_flight_and_failure_retains_old_items(tmp_path, monkeypatch):
    cache_path = tmp_path / "finance_news.json"
    svc = NewsService(cache_path=cache_path)
    now = datetime.now()
    item = _item("央行开展金融监管会议", "https://pbc.gov.cn/a", "pbc", now, "官方发布")
    item["published_ts"] = int(now.timestamp())
    calls = []

    def good_fetch():
        calls.append("fetch")
        return [item], [{"key": "pbc", "name": "中国人民银行", "ok": True, "count": 1, "error": None}], None

    monkeypatch.setattr(svc, "_fetch_blocking", good_fetch)

    async def scenario():
        a, b = await __import__("asyncio").gather(svc.get_feed(), svc.get_feed())
        assert a["total"] == 1 and b["total"] == 1
        assert len(calls) == 1  # 同时到达的两个页面请求只触发一次抓取
        snap = svc.snapshot()
        assert snap["updated_at"] == now.strftime("%Y-%m-%d %H:%M:%S")
        assert snap["categories"][1] == {"key": "policy", "label": "制度 / 监管", "count": 1}
        assert cache_path.exists()

        monkeypatch.setattr(svc, "_fetch_blocking", lambda: ([], [{"key": "pbc", "ok": False}], "所有源暂不可用"))
        failed = await svc.refresh(force=True)
        assert failed["total"] == 1  # 全部源失败时保留旧快照
        assert failed["items"][0]["title"] == "央行开展金融监管会议"
        assert failed["last_error"] == "所有源暂不可用"
        assert failed["updated_at"] == now.strftime("%Y-%m-%d %H:%M:%S")

    __import__("asyncio").run(scenario())

    # 新实例从磁盘恢复持久快照，无需等待网络。
    reloaded = NewsService(cache_path=cache_path).snapshot()
    assert reloaded["total"] == 1
    assert reloaded["items"][0]["title"] == "央行开展金融监管会议"
    assert reloaded["updated_at"] == now.strftime("%Y-%m-%d %H:%M:%S")


def test_date_only_rss_and_bad_source_response():
    import pytest

    from app.services.news import SourceUnavailable

    with pytest.raises(SourceUnavailable):
        _fetch_sina(FakeClient({SINA_ROLL: FakeResponse(status_code=500)}))
    with pytest.raises(SourceUnavailable):
        _fetch_google_news(FakeClient({GOOGLE_NEWS: FakeResponse(status_code=429)}))


def test_module_imports_expected_public_endpoints():
    # 防止延迟 import / 常量拼写错误；不发起真实网络请求。
    assert "pbc.gov.cn" in PBOC_NEWS
    assert "gov.cn" in GOV_POLICY
    assert "sina.com.cn" in SINA_ROLL
    assert news_module.POLICY_RE.search("金融监管新规发布")


def test_region_classification_for_domestic_and_overseas_subjects():
    assert _classify_region("中国人民银行开展金融监管座谈", "", "pbc", "中国人民银行") == "domestic"
    assert _classify_region("证监会部署资本市场改革", "", "google_news", "证券之星") == "domestic"
    assert _classify_region("Anthropic登陆纳斯达克100指数后继续下跌", "", "sina_finance", "环球市场播报") == "overseas"
    assert _classify_region("救市新招！韩国任命知名CEO接掌资本市场改革", "", "google_news", "富途牛牛") == "overseas"
    assert _classify_region("美通社：推动印尼资本市场改革议程", "", "google_news", "美通社") == "overseas"
    assert _classify_region("韩媒报道资本市场新政", "", "google_news", "아시아경제") == "overseas"
    # 海外媒体转载中国监管动态，按新闻主体仍归国内。
    assert _classify_region("《人民日报》：中证监部署稳市场建机制", "", "google_news", "AAstocks") == "domestic"
    item = _item("标普将英伟达信用评级下调至AA-", "https://example.com/nvda", "sina_finance", datetime.now(), publisher="环球市场播报")
    assert item["region"] == "overseas"
    assert item["region_label"] == "海外"


def test_feed_filter_combines_date_region_category_and_keyword():
    data = {
        "items": [
            {"id": "a", "title": "美国国债收益率上行", "summary": "海外市场", "publisher": "环球市场播报",
             "category": "market", "region": "overseas", "published_at": "2026-12-22 09:00"},
            {"id": "b", "title": "证监会发布资本市场新规", "summary": "国内政策", "publisher": "证券之星",
             "category": "policy", "region": "domestic", "published_at": "2026-12-22 10:00"},
            {"id": "c", "title": "中国人民银行公告", "summary": "流动性", "publisher": "中国人民银行",
             "category": "policy", "region": "domestic", "published_at": "2026-12-21 10:00"},
        ],
        "total": 3,
    }
    assert [x["id"] for x in _filter(data, on_date="2026-12-22")["items"]] == ["a", "b"]
    assert [x["id"] for x in _filter(data, region="overseas", on_date="2026-12-22")["items"]] == ["a"]
    assert [x["id"] for x in _filter(data, category="policy", region="domestic", q="证监会")["items"]] == ["b"]
    assert _filter(data, region="domestic", q="不存在")["filtered_total"] == 0


def test_legacy_cache_items_get_region_fields(tmp_path):
    cache_path = tmp_path / "finance_news.json"
    cache_path.write_text(json.dumps({"items": [
        {"id": "x", "title": "纽约股市继续上涨", "summary": "", "url": "https://example.com/x",
         "source_key": "sina_finance", "publisher": "环球市场播报", "category": "market",
         "published_at": "2026-12-22 09:00", "published_ts": 1}
    ]}, ensure_ascii=False), encoding="utf-8")
    snap = NewsService(cache_path=cache_path).snapshot()
    assert snap["items"][0]["region"] == "overseas"
    assert snap["items"][0]["region_label"] == "海外"
    assert snap["regions"] == [
        {"key": "all", "label": "全部地区", "count": 1},
        {"key": "domestic", "label": "国内", "count": 0},
        {"key": "overseas", "label": "海外", "count": 1},
    ]
