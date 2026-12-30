"""極速調度純邏輯測試：評分排序、首選動作／上車排序、簡寫、完成後排序。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fast_mode import (
    apply_completion,
    build_action,
    format_battery_bikes,
    rotate_candidates,
    score_candidates,
)
from muse_mode import build_station_records


def _row(name, cur20, std20, cur20e, std20e, zone="D1", empty=20):
    return {"場站名稱": name, "行政區": "臺東市", "路線區域": zone,
            "2.0 現況": cur20, "2.0 標準": std20,
            "2.0E 現況": cur20e, "2.0E 標準": std20e, "空位數": empty}


def test_score_prefers_max_volume_and_urgent():
    rows = [
        _row("小調度站", 4, 2, 2, 2),
        _row("大調度站", 12, 2, 2, 2),
        _row("快滿站", 6, 2, 2, 2, empty=1),
        _row("臺東轉運站", 12, 2, 2, 2),
        _row("符合站", 2, 2, 2, 2),
    ]
    candidates = score_candidates(build_station_records(rows), [])
    names = [c["station"] for c in candidates]
    assert names[0] == "大調度站"
    assert "符合站" not in names
    # 解放車站同調度量也要排在大調度站之後（降權）
    assert names.index("臺東轉運站") > names.index("大調度站")
    assert "快滿" in next(c["reason"] for c in candidates if c["station"] == "快滿站")


def test_important_and_done_and_capacity():
    rows = [
        _row("重要小站", 3, 2, 2, 2),
        _row("大調度站", 12, 2, 2, 2),
    ]
    records = build_station_records(rows, important=["重要小站"])
    candidates = score_candidates(records, [])
    assert candidates[0]["station"] == "重要小站"
    candidates = score_candidates(records, [], done_names=["重要小站"])
    assert [c["station"] for c in candidates] == ["大調度站"]
    # 車上已滿 16 台時不能再上車，可行量為 0 不推薦
    assert score_candidates(records, [0] * 16, done_names=["重要小站"]) == []


def test_action_unload_load_order_and_report():
    rows = [_row("人文學院", 10, 3, 1, 2)]
    record = build_station_records(rows)[0]
    next_record = build_station_records([_row("下一站", 0, 5, 5, 5)])[0]
    action = build_action(record, [1] * 8, next_record=next_record)
    assert (action["unload_20"], action["unload_20e"]) == (0, 1)
    assert (action["load_20"], action["load_20e"]) == (7, 0)
    assert action["load_order"] == [0] * 7
    assert action["report"] == "下0-1 上7"
    assert action["station_after_20"] == 3 and action["station_after_20e"] == 2
    assert action["truck_count_after"] == 14


def test_action_tied_report_and_completion():
    rows = [_row("綁車站", 1, 3, 0, 2)]
    record = build_station_records(rows, tied={"綁車站": (5, 3)})[0]
    action = build_action(record, [])
    # 有效 6/3，標準 3/2：解 5-3、入柱補 2-2、上 3-1
    assert action["report"] == "解5-3 入2-2 上3-1"
    candidate = {**record, **action}
    assert apply_completion([], candidate) == action["truck_order_after"]


def test_rotate_and_battery_format():
    candidates = [{"station": "A"}, {"station": "B"}, {"station": "C"}]
    assert [c["station"] for c in rotate_candidates(candidates, 1)] == ["B", "C", "A"]
    assert rotate_candidates([], 1) == []
    assert format_battery_bikes([]) == "無"
    assert format_battery_bikes(
        [{"pillar_no": "12", "battery_power": 22}]
    ) == "柱 12 · 22%"


def test_finalize_only_top3_and_minimal_html():
    from fast_mode import _station_html, finalize_candidates

    rows = [_row(f"站{i}", 12, 2, 2, 2) for i in range(6)]
    candidates = score_candidates(build_station_records(rows), [])
    top = finalize_candidates(candidates, [])
    assert len(top) == 3 and top[0]["report"]
    battery = {"low_bikes": [{"pillar_no": "3", "battery_power": 50}],
               "priority_bikes": []}
    primary_html = _station_html(top[0], battery, threshold=89,
                                 priority_threshold=40, primary=True)
    assert "≤89%" in primary_html and "≤40%" in primary_html
    alt_html = _station_html(top[1], battery, threshold=89,
                             priority_threshold=40, primary=False)
    assert "≤89%" not in alt_html and "≤40%" in alt_html
