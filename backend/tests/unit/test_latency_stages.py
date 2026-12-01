"""首字耗时分层（docs/06 §5.8）：``latency_stages`` 的口径测试。

前端「耗时明细」直接渲染后端算好的 stages，所以这里的约定必须稳定：
1. 按耗时降序，方便一眼看出哪一段在拖后腿；
2. 各层之和 = total（不足的归「其他开销」），否则条形图比例会说谎；
3. race_ms 与 pre_encode_ms 是同一段墙钟的前后两半（编码计时起点在竞速之后），
   直接相加即可，不能重复扣减重叠段。
"""
from __future__ import annotations

import pytest

from app.services.qa import latency_stages

pytestmark = pytest.mark.unit


def test_stages_sorted_desc_and_sum_to_total():
    latency = {
        "prepare": 40,
        "rewrite": 366,
        "race_ms": 200,
        "pre_encode_ms": 620,
        "retrieve": 240,
        "rerank": 1,
        "pre_refuse": 0,
        "prompt": 92,
        "llm_wait": 610,
        "gen_ms": 800,
        "llm_ttft": 2160,
        "total": 2969,
    }

    stages = latency_stages(latency)

    ms = [s["ms"] for s in stages]
    assert ms == sorted(ms, reverse=True)
    assert sum(ms) == latency["total"]
    # 零耗时层级不展示（pre_refuse=0 不出现）
    assert "pre_refuse" not in {s["key"] for s in stages}


def test_race_and_encode_sum_to_wall_clock():
    """竞速 200ms 后继续等编码 620ms：两段之和 820ms 就是该段真实墙钟。"""
    stages = {
        s["key"]: s["ms"]
        for s in latency_stages({"race_ms": 200, "pre_encode_ms": 620, "total": 820})
    }

    assert stages["race_ms"] == 200
    assert stages["pre_encode_ms"] == 620
    assert "other" not in stages


def test_encode_finished_within_race_is_dropped():
    """编码在竞速期间就返回（pre_encode_ms=0）：只出现扩展竞速一层。"""
    stages = latency_stages({"race_ms": 200, "pre_encode_ms": 0, "total": 200})

    keys = {s["key"] for s in stages}
    assert keys == {"race_ms"}


def test_keyword_mode_has_no_encode_stage():
    """keyword 模式跳过预编码：不出现向量编码。"""
    stages = latency_stages({"prepare": 30, "rewrite": 12, "retrieve": 104, "total": 146})

    keys = {s["key"] for s in stages}
    assert keys == {"prepare", "rewrite", "retrieve"}


def test_cache_replay_only_has_prepare_stage():
    stages = latency_stages({"prepare": 71, "llm_ttft": 71, "gen_ms": 12, "total": 83})

    assert [s["key"] for s in stages] == ["prepare", "gen_ms"]
