"""極速調度模式：一般分析／智慧調度／Muse 三合一的一頁工作台（概念版）。

設計（2026-12-30 阿北定版）：
- 畫面只留狀態列、下一站首選主卡、2 個備選站，其餘收合。
- 推算用 base_df 真實即時數；有效車數＝在站＋綁車，0/1 分開不互抵，
  一車最多 16 台，車上排序車頭往車尾（0=一般車、1=電動車）。
- 評分：最大調度量（可行量）為主，快滿／快沒車加權，重要站優先，
  市中心 D1 略優先，解放車站非重要時降權，維調場不排。
- 電池雙門檻：首選站兩個門檻都顯示，備選站只顯示第二門檻；
  只查首選＋備選共 3 站，資料來自既有 battery_ui_adapter（真資料）。
"""
from __future__ import annotations

import json
import math
import time

from muse_mode import (
    TRUCK_CAPACITY,
    build_station_records,
    parse_station_list,
    parse_tied_input,
    parse_truck_order,
)

# 解放車的地方：非重要站時降權避開（阿北 2026-12-29 定版）。
AVOID_STATIONS = {"臺東轉運站", "臺東縣政府文化處圖書館"}


# ---------------------------------------------------------------- 純邏輯
QUERY_MODE_MAP = {"muse": "Muse", "fast": "極速調度"}


def resolve_query_mode(query_value, last_applied):
    """Decide whether a ?mode= deep link should switch the work mode.

    Returns (mode_to_apply_or_None, new_last_applied). The link applies only
    when its value differs from the last one applied in this session, so a
    user who manually switches away is not bounced back by the still-present
    query param; opening a different ?mode= value applies again. No (or an
    unknown) query value never interferes and clears the remembered value.
    """
    value = str(query_value or "").strip().lower()
    mode = QUERY_MODE_MAP.get(value)
    if mode is None:
        return None, None
    if value == last_applied:
        return None, last_applied
    return mode, value


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    radius = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    value = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    return radius * 2 * math.atan2(math.sqrt(value), math.sqrt(max(0.0, 1 - value)))


def _unload_from_tail(order, need):
    """從車尾卸指定車種；回傳 (卸後排列, 最多需暫移台數)。"""
    order = list(order)
    max_temp_move = 0
    for bike_type in (0, 1):
        for _ in range(need.get(bike_type, 0)):
            if bike_type not in order:
                break
            idx = len(order) - 1 - order[::-1].index(bike_type)
            max_temp_move = max(max_temp_move, len(order) - 1 - idx)
            order.pop(idx)
    return order, max_temp_move


def _format_pair(count0: int, count1: int) -> str:
    """回報簡寫數字：一般-電動；只有一般車時只寫數字（例：上7）。"""
    if count1 == 0:
        return str(count0)
    return f"{count0}-{count1}"


def build_action(record: dict, truck_order, next_record: dict | None = None) -> dict:
    """依車上現況算本站可行下／上車、上車排序、結果與回報簡寫。"""
    truck_order = list(truck_order or [])
    diff20 = record.get("diff_20") or 0
    diff20e = record.get("diff_20e") or 0
    want_unload = {0: max(0, -diff20), 1: max(0, -diff20e)}
    unload = {
        0: min(want_unload[0], truck_order.count(0)),
        1: min(want_unload[1], truck_order.count(1)),
    }
    order_after_unload, temp_move = _unload_from_tail(truck_order, unload)
    space = max(0, TRUCK_CAPACITY - len(order_after_unload))
    want_load = {0: max(0, diff20), 1: max(0, diff20e)}
    load = {0: 0, 1: 0}
    # 載量不足時先上多出較多的車種（同量先一般車）， deterministic。
    for bike_type in sorted((0, 1), key=lambda t: (-want_load[t], t)):
        take = min(want_load[bike_type], space)
        load[bike_type] = take
        space -= take
    # 上車排序：下一站先下的車種放車尾（最後裝）。
    load_types = [0] * load[0] + [1] * load[1]
    if next_record is not None:
        next_unload0 = max(0, -(next_record.get("diff_20") or 0))
        next_unload1 = max(0, -(next_record.get("diff_20e") or 0))
        if next_unload1 > next_unload0:
            load_types.sort()            # 1 在後（車尾）
        elif next_unload0 > 0:
            load_types.sort(reverse=True)  # 0 在後（車尾）
    truck_after = order_after_unload + load_types

    tied0, tied1 = record.get("tied_20") or 0, record.get("tied_20e") or 0
    cur0, cur1 = record.get("cur_20") or 0, record.get("cur_20e") or 0
    # 解綁車入柱補標準的台數（簡寫的「入」）。
    into_dock = {
        0: min(tied0, max(0, (record.get("std_20") or 0) - cur0)),
        1: min(tied1, max(0, (record.get("std_20e") or 0) - cur1)),
    }
    parts = []
    if tied0 or tied1:
        parts.append(f"解{_format_pair(tied0, tied1)}")
    if into_dock[0] or into_dock[1]:
        parts.append(f"入{_format_pair(into_dock[0], into_dock[1])}")
    if unload[0] or unload[1]:
        parts.append(f"下{_format_pair(unload[0], unload[1])}")
    if load[0] or load[1]:
        parts.append(f"上{_format_pair(load[0], load[1])}")

    return {
        "unload_20": unload[0],
        "unload_20e": unload[1],
        "load_20": load[0],
        "load_20e": load[1],
        "load_order": load_types,
        "temp_move_max": temp_move,
        "truck_order_after": truck_after,
        "truck_count_after": len(truck_after),
        "station_after_20": (record.get("eff_20") or 0) + unload[0] - load[0],
        "station_after_20e": (record.get("eff_20e") or 0) + unload[1] - load[1],
        "feasible_volume": unload[0] + unload[1] + load[0] + load[1],
        "report": " ".join(parts) if parts else "無動作",
    }


def score_candidates(records, truck_order, *, done_names=None, distances=None) -> list[dict]:
    """依阿北定版邏輯評分排序候選站（只留有可行調度量的站）。"""
    done = set(done_names or [])
    distances = distances or {}
    candidates = []
    for record in records:
        name = record["station"]
        if name in done or record.get("diff_20") is None or record.get("diff_20e") is None:
            continue
        action = build_action(record, truck_order)
        volume = action["feasible_volume"]
        if volume <= 0:
            continue
        empty = record.get("empty_docks")
        total_bikes = (record.get("eff_20") or 0) + (record.get("eff_20e") or 0)
        score = volume * 10.0
        reasons = [f"調度量 {volume}"]
        if empty is not None and empty <= 3:
            score += (4 - empty) * 3
            reasons.append(f"快滿（空柱 {empty}）")
        if total_bikes <= 2:
            score += (3 - total_bikes) * 3
            reasons.append(f"快沒車（剩 {total_bikes} 台）")
        if record.get("important"):
            score += 1000  # 重要站優先於一般最大調度量
            reasons.append("重要站")
        if str(record.get("zone") or "").strip() == "D1":
            score += 2
            reasons.append("市中心 D1")
        if name in AVOID_STATIONS and not record.get("important"):
            score -= 30
            reasons.append("解放車站降權")
        distance = distances.get(name)
        if distance is not None:
            score -= min(distance, 20.0) * 0.5
            reasons.append(f"距離 {distance:.1f} km")
        score -= action["temp_move_max"] * 0.5
        candidates.append({
            **record,
            **action,
            "score": round(score, 2),
            "reason": "｜".join(reasons),
            "distance_km": distance,
        })
    candidates.sort(key=lambda c: (
        -c["score"],
        -c["feasible_volume"],
        c["distance_km"] if c["distance_km"] is not None else 999.0,
        c["station"],
    ))
    # 首選／備選的上車排序依下一候選站要下的車種決定車尾車種。
    for index, candidate in enumerate(candidates):
        next_record = candidates[index + 1] if index + 1 < len(candidates) else None
        candidate.update(build_action(candidate, truck_order, next_record=next_record))
    return candidates


def rotate_candidates(candidates, offset: int) -> list[dict]:
    if not candidates:
        return []
    offset %= len(candidates)
    return candidates[offset:] + candidates[:offset]


def apply_completion(truck_order, candidate: dict) -> list[int]:
    """完成本站後的新車上排序（以主卡動作為準）。"""
    return list(candidate.get("truck_order_after") or [])


def format_battery_bikes(bikes) -> str:
    """柱號＋電量清單文字；無符合車輛回「無」。"""
    items = [
        f"柱 {bike.get('pillar_no') or '?'} · {int(bike.get('battery_power', 0))}%"
        for bike in (bikes or [])
    ]
    return "　".join(items) if items else "無"


# ---------------------------------------------------------------- 頁面
def _battery_for_stations(st, candidates, *, threshold, priority_threshold, cache_key):
    """只查首選＋備選 3 站電池；session 快取 60 秒，避免每次重跑都打 API。"""
    cache = st.session_state.setdefault(cache_key, {})
    now = time.time()
    specs = []
    for candidate in candidates[:3]:
        entry = cache.get(candidate["station"])
        if not entry or now - entry["at"] > 60 or entry["thresholds"] != (threshold, priority_threshold):
            specs.append({"name": candidate["station"], "district": candidate.get("district") or ""})
    if specs:
        try:
            from battery_ui_adapter import query_stations_for_ui

            results = query_stations_for_ui(
                specs, threshold=threshold, priority_threshold=priority_threshold
            )
        except Exception as exc:  # 電池查不到不擋調度主卡
            results = {spec["name"]: {"error": str(exc)} for spec in specs}
        for name, result in results.items():
            cache[name] = {"at": now, "thresholds": (threshold, priority_threshold), "result": result}
    return {
        candidate["station"]: (cache.get(candidate["station"]) or {}).get("result")
        for candidate in candidates[:3]
    }


def _battery_lines(st, result, *, threshold, priority_threshold, both_thresholds):
    if not isinstance(result, dict) or result.get("error"):
        st.caption("🔋 電池：查詢失敗／尚未取得（不影響上下車推算）")
        return
    if both_thresholds:
        low = result.get("low_bikes") or []
        st.markdown(
            f"🔋 第一門檻 ≤{threshold}%：**{len(low)} 台**　{format_battery_bikes(low)}"
        )
    priority = result.get("priority_bikes") or []
    st.markdown(
        f"🔋 第二門檻 ≤{priority_threshold}%（紅色警示）：**{len(priority)} 台**　"
        f"{format_battery_bikes(priority)}"
    )


def render_fast_mode(
    base_df,
    *,
    configuration_type: str,
    shift: str,
    live_meta=None,
    token: str = "",
    thresholds=(89, 40),
    station_locations=None,
    shared_location=None,
) -> None:
    import streamlit as st

    threshold, priority_threshold = thresholds
    context = f"{token}::{configuration_type}::{shift}"
    truck_key = f"fast_truck_order::{context}"
    tied_key = f"fast_tied_input::{context}"
    important_key = f"fast_important_input::{context}"
    done_key = f"fast_done::{context}"
    offset_key = f"fast_offset::{context}"
    st.session_state.setdefault(done_key, [])
    st.session_state.setdefault(offset_key, 0)

    live_meta = live_meta if isinstance(live_meta, dict) else {}
    fetched_at = str(live_meta.get("fetched_at") or "尚未同步")
    source_time = str(live_meta.get("latest_source_time") or "").strip()

    st.markdown("### ⚡ 極速調度（概念版）")
    with st.container(border=True):
        st.caption(
            f"配置 {configuration_type}｜班別 {shift}｜場站 {len(base_df)} 站｜"
            f"即時資料 {fetched_at}" + (f"｜官方時間 {source_time}" if source_time else "")
        )
        truck_text = st.text_input(
            "車上排序（車頭往車尾，0=一般車 1=電動車，空車留空）",
            key=truck_key,
        )
        truck_order = parse_truck_order(truck_text)
        tail = truck_order[-1] if truck_order else "—"
        st.caption(
            f"🚚 車上 {len(truck_order)} 台"
            f"（0 車 {truck_order.count(0)}｜1 車 {truck_order.count(1)}）｜車尾 {tail}"
        )

    tied, tied_errors = parse_tied_input(st.session_state.get(tied_key, ""))
    important = parse_station_list(st.session_state.get(important_key, ""))
    records = build_station_records(
        base_df.to_dict("records"), tied=tied, important=important
    )

    distances = {}
    if isinstance(shared_location, dict) and isinstance(station_locations, dict):
        try:
            origin_lat = float(shared_location["latitude"])
            origin_lon = float(shared_location["longitude"])
            for name, location in station_locations.items():
                if isinstance(location, dict):
                    distances[name] = haversine_km(
                        origin_lat, origin_lon,
                        float(location["latitude"]), float(location["longitude"]),
                    )
        except (KeyError, TypeError, ValueError):
            distances = {}

    started = time.perf_counter()
    candidates = score_candidates(
        records, truck_order,
        done_names=st.session_state[done_key], distances=distances,
    )
    elapsed_ms = (time.perf_counter() - started) * 1000
    ranked = rotate_candidates(candidates, int(st.session_state[offset_key] or 0))
    top = ranked[:3]
    battery = _battery_for_stations(
        st, top, threshold=threshold, priority_threshold=priority_threshold,
        cache_key=f"fast_battery_cache::{context}",
    ) if top else {}

    if not top:
        st.success("目前沒有需要調度的場站（或本班已完成清單已涵蓋全部候選站）。")
    else:
        primary = top[0]

        def _complete(candidate=primary):
            st.session_state[truck_key] = "".join(
                str(item) for item in apply_completion(truck_order, candidate)
            )
            done = list(st.session_state.get(done_key) or [])
            if candidate["station"] not in done:
                done.append(candidate["station"])
            st.session_state[done_key] = done
            st.session_state[offset_key] = 0

        def _swap():
            st.session_state[offset_key] = int(st.session_state.get(offset_key) or 0) + 1

        with st.container(border=True):
            st.markdown(f"#### ➡️ 下一站首選：{primary['station']}")
            st.caption(
                f"目前 {primary['cur_20']}／{primary['cur_20e']}｜"
                f"標準 {primary['std_20']}／{primary['std_20e']}｜"
                f"空柱 {primary['empty_docks'] if primary['empty_docks'] is not None else '—'}"
                + (f"｜距離 {primary['distance_km']:.1f} km" if primary.get("distance_km") is not None else "")
            )
            st.caption(f"選站理由：{primary['reason']}｜本次推算 {elapsed_ms:.1f} ms")
            if primary["tied_20"] or primary["tied_20e"]:
                st.markdown(
                    f"🔓 解綁車：0 車 {primary['tied_20']} 台｜1 車 {primary['tied_20e']} 台"
                )
            st.markdown(
                f"⬇️ 下車：0 車 {primary['unload_20']} 台｜1 車 {primary['unload_20e']} 台　"
                f"⬆️ 上車：0 車 {primary['load_20']} 台｜1 車 {primary['load_20e']} 台"
            )
            if primary["load_order"]:
                st.markdown(
                    "🔢 上車排序：" + " ".join(str(item) for item in primary["load_order"])
                )
            if primary["temp_move_max"]:
                st.caption(f"車尾暫移最多 {primary['temp_move_max']} 台取車（手動調整永遠允許）")
            _battery_lines(
                st, battery.get(primary["station"]),
                threshold=threshold, priority_threshold=priority_threshold,
                both_thresholds=True,
            )
            st.markdown(
                f"✅ 結果：站上 {primary['station_after_20']}／{primary['station_after_20e']}｜"
                f"車上 {primary['truck_count_after']} 台"
            )
            st.code(primary["report"], language="text")
            done_col, swap_col = st.columns(2)
            done_col.button("完成本站", key=f"fast_done_btn::{context}",
                            on_click=_complete, use_container_width=True)
            swap_col.button("換備選站", key=f"fast_swap_btn::{context}",
                            on_click=_swap, use_container_width=True)

        if len(top) > 1:
            st.markdown("#### 備選站（只顯示第二門檻）")
            for candidate in top[1:]:
                with st.container(border=True):
                    st.markdown(f"**{candidate['station']}**")
                    st.caption(
                        f"目前 {candidate['cur_20']}／{candidate['cur_20e']}｜"
                        f"標準 {candidate['std_20']}／{candidate['std_20e']}｜{candidate['reason']}"
                    )
                    st.caption(
                        f"下 0 車 {candidate['unload_20']}｜1 車 {candidate['unload_20e']}　"
                        f"上 0 車 {candidate['load_20']}｜1 車 {candidate['load_20e']}"
                    )
                    _battery_lines(
                        st, battery.get(candidate["station"]),
                        threshold=threshold, priority_threshold=priority_threshold,
                        both_thresholds=False,
                    )

    with st.expander("全部場站差量（前 10 站）／站名搜尋", expanded=False):
        keyword = st.text_input("站名關鍵字", key=f"fast_filter::{context}")
        shown = [r for r in records if keyword.strip() in r["station"]] if keyword.strip() else candidates[:10]
        for record in shown:
            st.caption(
                f"{record['station']}｜目前 {record['cur_20']}／{record['cur_20e']}｜"
                f"標準 {record['std_20']}／{record['std_20e']}｜"
                f"差量 {record['diff_20']}／{record['diff_20e']}"
            )
    with st.expander("綁車／重要站輸入", expanded=False):
        st.text_area("綁車（每行：站名 綁車0車 綁車1車）", key=tied_key, height=90)
        st.text_area("重要場站（每行一站）", key=important_key, height=70)
        if tied_errors:
            st.warning(f"綁車輸入格式有誤，未採用：{'、'.join(tied_errors)}")
    with st.expander("本班已完成／結構化摘要", expanded=False):
        done_names = list(st.session_state.get(done_key) or [])
        st.caption("已完成：" + ("、".join(done_names) if done_names else "尚無"))

        def _reset_done():
            st.session_state[done_key] = []
            st.session_state[offset_key] = 0

        st.button("重置已完成清單", key=f"fast_reset_done::{context}", on_click=_reset_done)
        summary = {
            "mode": "fast",
            "configuration": configuration_type,
            "shift": shift,
            "live_fetched_at": fetched_at,
            "compute_ms": round(elapsed_ms, 2),
            "truck_order": truck_order,
            "thresholds": {"first": threshold, "second": priority_threshold},
            "candidates": [
                {
                    "station": c["station"], "score": c["score"], "reason": c["reason"],
                    "unload": [c["unload_20"], c["unload_20e"]],
                    "load": [c["load_20"], c["load_20e"]],
                    "load_order": c["load_order"], "report": c["report"],
                }
                for c in top
            ],
            "done": done_names,
        }
        st.code(json.dumps(summary, ensure_ascii=False), language="json")
