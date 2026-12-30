"""Muse 模式純邏輯測試：綁車比對、分趟上限、車上排序、車號解析。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from muse_mode import (
    build_station_records,
    parse_bike_numbers,
    parse_tied_input,
    parse_truck_order,
    plan_trips,
)


def _row(name, cur20, std20, cur20e, std20e):
    return {"場站名稱": name, "行政區": "臺東市", "路線區域": "D1",
            "2.0 現況": cur20, "2.0 標準": std20,
            "2.0E 現況": cur20e, "2.0E 標準": std20e, "空位數": 0}


# 2026-12-28 晚間 6 站驗收資料（工作本身先不動，僅作範例）
SIX = [
    _row("臺東表演藝術創生基地", 8, 2, 5, 2),
    _row("秀泰影城", 0, 2, 4, 5),
    _row("柳州街停車場", 2, 2, 10, 12),
    _row("福建路與大同路口", 1, 6, 8, 8),
    _row("復興路128號", 5, 3, 6, 4),
    _row("大同路與精誠路口", 2, 3, 9, 5),
]
TIED_TEXT = """臺東表演藝術創生基地 5 0
秀泰影城 3 3
柳州街停車場 5 0
福建路與大同路口 8 3
復興路128號 2 0
大同路與精誠路口 5 2"""


def test_parse_inputs():
    tied, errors = parse_tied_input(TIED_TEXT + "\n壞行")
    assert tied["秀泰影城"] == (3, 3) and errors == ["壞行"]
    assert parse_truck_order("0 0 1 1") == [0, 0, 1, 1]
    assert parse_truck_order("0011") == [0, 0, 1, 1]
    assert parse_bike_numbers("1234567\n1234567, 7654321") == ["1234567", "7654321"]


def test_tied_effective_counts():
    tied, _ = parse_tied_input(TIED_TEXT)
    records = {r["station"]: r for r in build_station_records(SIX, tied=tied)}
    # 秀泰只看在站是缺車，綁車解開後變多車
    assert records["秀泰影城"]["diff_20"] == 1
    assert records["秀泰影城"]["diff_20e"] == 2
    assert records["臺東表演藝術創生基地"]["diff_20"] == 11
    assert records["柳州街停車場"]["diff_20e"] == -2


def test_plan_trips_capacity_and_totals():
    tied, _ = parse_tied_input(TIED_TEXT)
    records = build_station_records(SIX, tied=tied)
    plan = plan_trips(records, truck_order=[])
    assert plan["total_load_20"] == 28
    assert plan["total_load_20e"] == 16
    assert plan["total_unload_20e"] == 2
    assert len(plan["trips"]) == 3
    for trip in plan["trips"]:
        for step in trip["steps"]:
            assert step["truck_count_after"] <= 16
    # 柳州街缺的 2 台電車由同趟先前站上車的電車供應，不必從維調場帶
    assert sum(t["bring_from_depot"]["20e"] for t in plan["trips"]) == 0


def test_truck_order_unload_from_tail():
    rows = [_row("缺電站", 5, 5, 0, 2), _row("多車站", 8, 5, 5, 5)]
    records = build_station_records(rows, important=["缺電站"])
    plan = plan_trips(records, truck_order=[0, 0, 1, 1])
    steps = [s for t in plan["trips"] for s in t["steps"]]
    unload_step = next(s for s in steps if s["station"] == "缺電站")
    assert unload_step["unload_20e"] == 2
    assert unload_step["temp_move_max"] == 0  # 電車在車尾，不用暫移



def test_shown_records_not_empty_at_opening():
    from muse_mode import select_shown_records
    records = build_station_records(SIX)
    # 開場未輸入任何任務站：不能是空的，且最大調度量站在最前段
    shown = select_shown_records(records)
    assert shown, "opening JSON must not be empty"
    assert shown[0]["station"] == "臺東表演藝術創生基地"
    # 任務站即使調度量小也要在顯示清單內
    shown2 = select_shown_records(records, task_names=["柳州街停車場"], limit=2)
    assert "柳州街停車場" in [r["station"] for r in shown2]
    # 關鍵字查特定站
    assert [r["station"] for r in select_shown_records(records, keyword="秀泰")] == ["秀泰影城"]


if __name__ == "__main__":
    test_parse_inputs()
    test_tied_effective_counts()
    test_plan_trips_capacity_and_totals()
    test_truck_order_unload_from_tail()
    test_shown_records_not_empty_at_opening()
    print("muse_mode tests passed")

