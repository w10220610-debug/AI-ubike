"""極速調度純邏輯測試：評分排序、首選動作／上車排序、簡寫、完成後排序。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fast_mode import (
    NTTU_ZHIBEN_STATIONS,
    apply_completion,
    build_action,
    format_battery_bikes,
    order_candidates,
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


def test_select_alt_becomes_primary_and_battery_format():
    candidates = [{"station": "A"}, {"station": "B"}, {"station": "C"}]
    # 點備選 B：B 變首選，原首選 A 回到備選列第一個，不消失。
    assert [c["station"] for c in order_candidates(candidates, "B")] == ["B", "A", "C"]
    assert [c["station"] for c in order_candidates(candidates, "C")] == ["C", "A", "B"]
    # 沒選／選到的站已不在候選：照評分順序。
    assert [c["station"] for c in order_candidates(candidates, None)] == ["A", "B", "C"]
    assert [c["station"] for c in order_candidates(candidates, "Z")] == ["A", "B", "C"]
    assert order_candidates([], "B") == []
    assert format_battery_bikes([]) == "無"
    # 只顯示柱號，不顯示每台電量百分比。
    formatted = format_battery_bikes(
        [{"pillar_no": "02", "battery_power": 43},
         {"pillar_no": "07", "battery_power": 65}]
    )
    assert formatted == "柱 02　柱 07"
    assert "%" not in formatted and "43" not in formatted


def test_alt_card_is_button_and_swap_button_removed():
    from fast_mode import _alt_button_label

    rows = [_row("備選站", 8, 2, 3, 2)]
    candidate = score_candidates(build_station_records(rows), [])[0]
    battery = {"low_bikes": [{"pillar_no": "3", "battery_power": 50}],
               "priority_bikes": [{"pillar_no": "7", "battery_power": 31}]}
    label = _alt_button_label(candidate, battery, priority_threshold=40)
    assert "備選站" in label and "目前 8／3" in label and "標準 2／2" in label
    assert "≤40%" in label and "柱 7" in label and "31%" not in label
    assert "≤89%" not in label  # 備選只顯示第二門檻
    source = (Path(__file__).resolve().parents[1] / "fast_mode.py").read_text(
        encoding="utf-8"
    )
    assert 'button("換備選站"' not in source and "fast_swap" not in source
    assert "_alt_button_label" in source and "完成本站" in source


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


def test_nttu_zhiben_excluded_from_recommendations():
    # 東大歸外圍知本：就算調度量最大，自動推薦也不出現東大 9 站。
    rows = [_row(name, 14, 2, 6, 2) for name in sorted(NTTU_ZHIBEN_STATIONS)]
    rows.append(_row("市中心站", 5, 2, 2, 2))
    candidates = score_candidates(build_station_records(rows), [])
    names = [c["station"] for c in candidates]
    assert names == ["市中心站"]
    assert not (set(names) & NTTU_ZHIBEN_STATIONS)


def test_nttu_zhiben_important_and_search_still_available():
    # 指定重要站時東大站仍進推薦；手動搜尋查 records 也仍含東大站。
    rows = [
        _row("臺東大學鏡心書院", 8, 2, 3, 2),
        _row("市中心站", 12, 2, 2, 2),
    ]
    records = build_station_records(rows, important=["臺東大學鏡心書院"])
    candidates = score_candidates(records, [])
    assert candidates[0]["station"] == "臺東大學鏡心書院"
    shown = [r for r in records if "鏡心" in r["station"]]
    assert [r["station"] for r in shown] == ["臺東大學鏡心書院"]


def test_search_entries_cover_all_stations_including_nttu():
    from fast_mode import build_search_entries

    rows = [_row(name, 14, 2, 6, 2) for name in sorted(NTTU_ZHIBEN_STATIONS)]
    rows.append(_row("市中心站", 1, 5, 0, 3))
    rows.append(_row("符合站", 2, 2, 2, 2))
    records = build_station_records(rows)
    entries = build_search_entries(records, [0, 0, 1])
    names = [e["name"] for e in entries]
    # 全部場站都搜得到：東大 9 站、配置正常站都不被推薦邏輯擋掉。
    assert NTTU_ZHIBEN_STATIONS <= set(names)
    assert "符合站" in names and len(entries) == len(rows)
    city = next(e for e in entries if e["name"] == "市中心站")
    assert "目前 1／0" in city["status"] and "標準 5／3" in city["status"]
    # 車上有 0 車 2 台、1 車 1 台：下 2／1、上 0／0
    assert "⬇️下 2／1" in city["status"] and "⬆️上 0／0" in city["status"]


def test_search_select_becomes_primary_even_outside_candidates():
    from fast_mode import promote_selected

    rows = [
        _row("市中心大站", 12, 2, 2, 2),
        _row("臺東大學鏡心書院", 8, 2, 3, 2),   # 東大：推薦排除
        _row("符合站", 2, 2, 2, 2),              # 無可行量：不在候選
        _row("已完成站", 10, 2, 2, 2),
    ]
    records = build_station_records(rows)
    candidates = score_candidates(records, [], done_names=["已完成站"])
    assert [c["station"] for c in candidates] == ["市中心大站"]
    for picked in ("臺東大學鏡心書院", "符合站", "已完成站"):
        ranked = promote_selected(records, candidates, picked, [])
        # 搜尋點選直接變首選主卡，原首選回到備選列第一個、不消失。
        assert ranked[0]["station"] == picked
        assert ranked[1]["station"] == "市中心大站"
        assert ranked[0]["report"]  # 主卡動作／簡寫有算出來
    # 點到已在候選的站：比照備選互換；沒選／查無此站：照評分順序。
    assert promote_selected(records, candidates, "市中心大站", [])[0]["station"] == "市中心大站"
    assert promote_selected(records, candidates, None, []) == candidates
    assert promote_selected(records, candidates, "不存在站", []) == candidates


def test_fast_floating_search_and_analysis_button_wiring():
    root = Path(__file__).resolve().parents[1]
    app_source = (root / "app.py").read_text(encoding="utf-8")
    fast_source = (root / "fast_mode.py").read_text(encoding="utf-8")
    # 極速頁自己渲染懸浮工具列並傳全部場站搜尋資料，點選以 fast_station 回來。
    assert 'page_mode="極速調度"' in app_source
    assert "fast_entries=_fast_search_entries" in app_source
    assert 'searchParams.set("fast_station", station.name)' in app_source
    assert 'st.query_params.get("fast_station")' in fast_source
    assert "build_search_entries" in fast_source
    # 「分析」鍵只在一般分析顯示（跳分析結果區），極速／智慧調度不顯示。
    assert 'if page_mode == "一般分析" else ""' in app_source
    # 更新、電池懸浮按鈕保留在共用工具列，極速模式照常可用。
    assert "uft-refresh" in app_source and "uft-battery" in app_source
