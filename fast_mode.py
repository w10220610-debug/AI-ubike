"""極速調度模式：介面全部簡化，只留重要資料（2026-12-30 阿北定版）。

設計：
- 畫面只留狀態列、首選主卡、2 個備選站與必要輸入；說明／理由／摘要全拿掉。
- 首選主卡用單一 HTML 區塊渲染；備選站整卡就是按鈕，點哪站哪站變首選，
  不再有「換備選站」小按鈕。互動元件只留車上排序、備選卡、完成本站、收合設定。
- 推算用 base_df 真實即時數；有效車數＝在站＋綁車，0/1 分開不互抵，
  一車最多 16 台，車上排序車頭往車尾（0=一般車、1=電動車）。
- 評分：最大調度量（可行量）為主，快滿／快沒車加權，重要站優先，
  市中心 D1 略優先，解放車站非重要時降權，維調場不排。
- 電池雙門檻：首選站兩個門檻都顯示，備選站只顯示第二門檻；
  只查首選＋備選共 3 站，資料來自既有 battery_ui_adapter（真資料）。
"""
from __future__ import annotations

import html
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

# 東大知本校區歸外圍、偏知本，離市區有距離（阿北 2026-12-30 附地圖明定）：
# 自動推薦（首選＋備選）不出現這 9 站；指定為重要站時仍可進推薦，
# 手動搜尋直接查 records、不經 score_candidates，照樣查得到。
NTTU_ZHIBEN_STATIONS = {
    "國立臺東大學知本校區正門",
    "臺東大學人文學院",
    "臺東大學師範學院",
    "臺東大學理工學院",
    "臺東大學第一學生宿舍",
    "臺東大學第二宿舍餐飲中心",
    "臺東大學學生活動中心",
    "臺東大學鏡心書院",
    "圖書資訊館及行政服務大樓",
}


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
        if name in NTTU_ZHIBEN_STATIONS and not record.get("important"):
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
    return candidates


def finalize_candidates(candidates, truck_order):
    """只對要顯示的首選＋備選重算上車排序（依下一站要下的車種排車尾）。"""
    top = list(candidates[:3])
    for index, candidate in enumerate(top):
        next_record = candidates[index + 1] if index + 1 < len(candidates) else None
        candidate.update(build_action(candidate, truck_order, next_record=next_record))
    return top


def order_candidates(candidates, selected_name=None) -> list[dict]:
    """點選備選站後重排顯示順序：被點的站變首選，其餘照評分順序跟在後面。

    原本的首選因此回到備選列（第二個），不會消失；選到的站若已不在候選
    （已完成／可行量變 0）就忽略選擇，照評分順序顯示。
    """
    candidates = list(candidates or [])
    if not candidates or not selected_name:
        return candidates
    selected = [c for c in candidates if c["station"] == selected_name]
    if not selected:
        return candidates
    return selected + [c for c in candidates if c["station"] != selected_name]


def promote_selected(records, candidates, selected_name, truck_order) -> list[dict]:
    """搜尋／點選指定站直接變首選主卡，原首選回到備選列第一個。

    指定站不在自動推薦候選裡也要能變首選：東大 9 站（推薦排除）、
    已完成站、目前無可行調度量的站，都從 records 直接建主卡動作；
    其餘候選照評分順序跟在後面，不消失。
    """
    candidates = list(candidates or [])
    if not selected_name:
        return candidates
    ordered = order_candidates(candidates, selected_name)
    if ordered and ordered[0]["station"] == selected_name:
        return ordered
    record = next((r for r in records or [] if r["station"] == selected_name), None)
    if record is None:
        return candidates
    manual = {
        **record,
        **build_action(record, truck_order),
        "score": None,
        "reason": "搜尋指定",
        "distance_km": None,
    }
    return [manual] + [c for c in candidates if c["station"] != selected_name]


def build_search_entries(records, truck_order) -> list[dict]:
    """懸浮搜尋資料：全部場站（含東大 9 站），每筆帶目前／標準與下／上車。

    前端即時過濾、點選後以 ?fast_station= 回到極速頁變首選主卡；
    推薦排除東大不影響搜尋，配置正常／已完成的站也照樣搜得到、點得動。
    """
    entries = []
    for record in records or []:
        action = build_action(record, truck_order)
        def _disp(value):
            return "—" if value is None else value
        entries.append({
            "name": record["station"],
            "region": "｜".join(
                part for part in (record.get("district"), record.get("zone")) if part
            ),
            "status": (
                f"目前 {_disp(record.get('cur_20'))}／{_disp(record.get('cur_20e'))}"
                f"｜標準 {record.get('std_20')}／{record.get('std_20e')}"
                f"｜⬇️下 {action['unload_20']}／{action['unload_20e']}"
                f" ⬆️上 {action['load_20']}／{action['load_20e']}"
            ),
        })
    return entries


def apply_completion(truck_order, candidate: dict) -> list[int]:
    """完成本站後的新車上排序（以主卡動作為準）。"""
    return list(candidate.get("truck_order_after") or [])


def format_battery_bikes(bikes) -> str:
    """只顯示柱號清單（不顯示每台電量）；無符合車輛回「無」。"""
    items = [
        f"柱 {bike.get('pillar_no') or '?'}"
        for bike in (bikes or [])
    ]
    return "　".join(items) if items else "無"


# ---------------------------------------------------------------- 頁面
_CSS = """
<style>
.fx{font-size:1rem;line-height:1.45}
.fx-status{opacity:.75;font-size:.85rem;margin:.1rem 0 .5rem}
.fx-card{border:2px solid rgba(120,200,255,.55);border-radius:14px;padding:.7rem .85rem;margin:.4rem 0}
.fx-alt{border:1px solid rgba(150,150,150,.4);border-radius:12px;padding:.5rem .75rem;margin:.35rem 0;opacity:.92}
.fx-name{font-size:1.45rem;font-weight:900}
.fx-alt .fx-name{font-size:1.05rem}
.fx-row{margin:.15rem 0}
.fx-big{font-size:1.25rem;font-weight:800}
.fx-report{display:block;font-size:1.3rem;font-weight:900;letter-spacing:.05em;
  background:rgba(120,200,255,.14);border-radius:10px;padding:.45rem .7rem;margin:.45rem 0;user-select:all}
.fx-red{color:#ff5252;font-weight:800}
div[class*="st-key-fast_alt_"] button{width:100%;height:auto;min-height:4.5rem;
  padding:.65rem .85rem;border-radius:12px;text-align:left;justify-content:flex-start;
  white-space:normal;line-height:1.45;margin:.2rem 0}
div[class*="st-key-fast_alt_"] button p{text-align:left;font-size:1rem;margin:0}
</style>
"""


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


def _battery_html(result, *, threshold, priority_threshold, both_thresholds) -> str:
    if not isinstance(result, dict) or result.get("error"):
        return '<div class="fx-row">🔋 —</div>'
    rows = []
    if both_thresholds:
        low = result.get("low_bikes") or []
        rows.append(
            f'<div class="fx-row">🔋 ≤{threshold}%：<b>{len(low)} 台</b>　'
            f'{html.escape(format_battery_bikes(low))}</div>'
        )
    priority = result.get("priority_bikes") or []
    rows.append(
        f'<div class="fx-row">🔋 <span class="fx-red">≤{priority_threshold}%：'
        f'{len(priority)} 台</span>　{html.escape(format_battery_bikes(priority))}</div>'
    )
    return "".join(rows)


def _station_html(candidate, battery_result, *, threshold, priority_threshold, primary) -> str:
    esc = html.escape
    empty = candidate["empty_docks"] if candidate["empty_docks"] is not None else "—"
    distance = (
        f'｜{candidate["distance_km"]:.1f} km' if candidate.get("distance_km") is not None else ""
    )
    rows = [
        f'<div class="fx-name">{"➡️ " if primary else ""}{esc(candidate["station"])}</div>',
        f'<div class="fx-row">目前 <b>{candidate["cur_20"] if candidate["cur_20"] is not None else "—"}'
        f'／{candidate["cur_20e"] if candidate["cur_20e"] is not None else "—"}</b>'
        f'｜標準 {candidate["std_20"]}／{candidate["std_20e"]}｜空柱 {empty}{distance}</div>',
    ]
    if candidate["tied_20"] or candidate["tied_20e"]:
        rows.append(
            f'<div class="fx-row">🔓 解綁車：0 車 {candidate["tied_20"]}｜1 車 {candidate["tied_20e"]}</div>'
        )
    rows.append(
        f'<div class="fx-row fx-big">⬇️ 下 {candidate["unload_20"]}／{candidate["unload_20e"]}'
        f'　⬆️ 上 {candidate["load_20"]}／{candidate["load_20e"]}</div>'
    )
    if primary:
        if candidate["load_order"]:
            rows.append(
                '<div class="fx-row">🔢 上車排序：<b>'
                + " ".join(str(item) for item in candidate["load_order"]) + "</b></div>"
            )
        if candidate["temp_move_max"]:
            rows.append(f'<div class="fx-row">車尾暫移最多 {candidate["temp_move_max"]} 台</div>')
    rows.append(_battery_html(
        battery_result, threshold=threshold,
        priority_threshold=priority_threshold, both_thresholds=primary,
    ))
    if primary:
        rows.append(
            f'<div class="fx-row">✅ 站上 {candidate["station_after_20"]}／'
            f'{candidate["station_after_20e"]}｜車上 {candidate["truck_count_after"]} 台</div>'
            f'<code class="fx-report">{esc(candidate["report"])}</code>'
        )
    return f'<div class="{"fx-card" if primary else "fx-alt"}">' + "".join(rows) + "</div>"


def _alt_button_label(candidate, battery_result, *, priority_threshold) -> str:
    """備選站整卡按鈕的文字：資訊與原本備選卡相同，點下去就變首選。"""
    empty = candidate["empty_docks"] if candidate["empty_docks"] is not None else "—"
    distance = (
        f'｜{candidate["distance_km"]:.1f} km' if candidate.get("distance_km") is not None else ""
    )
    lines = [
        f'**{candidate["station"]}**　👆 點這站改為首選',
        f'目前 {candidate["cur_20"] if candidate["cur_20"] is not None else "—"}'
        f'／{candidate["cur_20e"] if candidate["cur_20e"] is not None else "—"}'
        f'｜標準 {candidate["std_20"]}／{candidate["std_20e"]}｜空柱 {empty}{distance}',
    ]
    if candidate["tied_20"] or candidate["tied_20e"]:
        lines.append(f'🔓 解綁車：0 車 {candidate["tied_20"]}｜1 車 {candidate["tied_20e"]}')
    lines.append(
        f'⬇️ 下 {candidate["unload_20"]}／{candidate["unload_20e"]}'
        f'　⬆️ 上 {candidate["load_20"]}／{candidate["load_20e"]}'
    )
    if not isinstance(battery_result, dict) or battery_result.get("error"):
        lines.append("🔋 —")
    else:
        priority = battery_result.get("priority_bikes") or []
        lines.append(
            f':red[🔋 ≤{priority_threshold}%：{len(priority)} 台]　'
            f'{format_battery_bikes(priority)}'
        )
    return "  \n".join(lines)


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
) -> list[dict]:
    """渲染極速頁；回傳懸浮搜尋資料（全部場站）給 app.py 掛右側工具列。"""
    import streamlit as st

    threshold, priority_threshold = thresholds
    context = f"{token}::{configuration_type}::{shift}"
    truck_key = f"fast_truck_order::{context}"
    tied_key = f"fast_tied_input::{context}"
    important_key = f"fast_important_input::{context}"
    done_key = f"fast_done::{context}"
    selected_key = f"fast_selected::{context}"
    st.session_state.setdefault(done_key, [])

    truck_text = st.text_input(
        "🚚 車上排序（車頭→車尾，0=一般 1=電動）",
        key=truck_key, placeholder="空車留空",
    )
    truck_order = parse_truck_order(truck_text)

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

    # 懸浮搜尋點選以 ?fast_station= 回來：先存進 session 再清網址參數，
    # 避免清參數觸發 rerun 時遺失選擇（比照智慧調度 dispatch_station）。
    requested_station = str(st.query_params.get("fast_station") or "").strip()
    if requested_station:
        if any(r["station"] == requested_station for r in records):
            st.session_state[selected_key] = requested_station
        del st.query_params["fast_station"]

    candidates = score_candidates(
        records, truck_order,
        done_names=st.session_state[done_key], distances=distances,
    )
    ranked = promote_selected(
        records, candidates, st.session_state.get(selected_key), truck_order
    )
    if ranked and ranked[0].get("distance_km") is None:
        ranked[0]["distance_km"] = distances.get(ranked[0]["station"])
    top = finalize_candidates(ranked, truck_order)
    battery = _battery_for_stations(
        st, top, threshold=threshold, priority_threshold=priority_threshold,
        cache_key=f"fast_battery_cache::{context}",
    ) if top else {}

    live_meta = live_meta if isinstance(live_meta, dict) else {}
    fetched_at = str(live_meta.get("fetched_at") or "尚未同步")
    tail = truck_order[-1] if truck_order else "—"
    status = (
        f'<div class="fx-status">{html.escape(configuration_type)}｜{html.escape(shift)}'
        f'｜{html.escape(fetched_at)}｜🚚 {len(truck_order)} 台'
        f'（0 車 {truck_order.count(0)}｜1 車 {truck_order.count(1)}）車尾 {tail}</div>'
    )
    if not top:
        body = '<div class="fx-card"><div class="fx-name">✅ 無需調度</div></div>'
    else:
        body = _station_html(
            top[0], battery.get(top[0]["station"]),
            threshold=threshold, priority_threshold=priority_threshold,
            primary=True,
        )
    # 狀態列＋首選主卡一次 HTML 渲染；備選站整卡是按鈕，點哪站哪站變首選。
    st.markdown(_CSS + f'<div class="fx">{status}{body}</div>', unsafe_allow_html=True)

    if top:
        primary = top[0]

        def _select(station_name):
            st.session_state[selected_key] = station_name

        for index, candidate in enumerate(top[1:], start=1):
            st.button(
                _alt_button_label(
                    candidate, battery.get(candidate["station"]),
                    priority_threshold=priority_threshold,
                ),
                key=f"fast_alt_{index}",
                on_click=_select, args=(candidate["station"],),
                use_container_width=True,
            )

        def _complete(candidate=primary):
            st.session_state[truck_key] = "".join(
                str(item) for item in apply_completion(truck_order, candidate)
            )
            done = list(st.session_state.get(done_key) or [])
            if candidate["station"] not in done:
                done.append(candidate["station"])
            st.session_state[done_key] = done
            st.session_state[selected_key] = None

        st.button("✅ 完成本站", key=f"fast_done_btn::{context}",
                  on_click=_complete, use_container_width=True, type="primary")

    with st.expander("設定／搜尋", expanded=False):
        st.text_area("綁車（每行：站名 綁車0車 綁車1車）", key=tied_key, height=80)
        st.text_area("重要場站（每行一站）", key=important_key, height=60)
        if tied_errors:
            st.caption(f"綁車格式有誤未採用：{'、'.join(tied_errors)}")
        keyword = st.text_input("站名搜尋", key=f"fast_filter::{context}")
        if keyword.strip():
            shown = [r for r in records if keyword.strip() in r["station"]][:10]
            st.markdown("<br>".join(
                f'{html.escape(r["station"])}｜目前 {r["cur_20"]}／{r["cur_20e"]}'
                f'｜標準 {r["std_20"]}／{r["std_20e"]}'
                f'｜差量 {r["diff_20"]}／{r["diff_20e"]}'
                for r in shown
            ) or "查無場站", unsafe_allow_html=True)

        def _reset_done():
            st.session_state[done_key] = []
            st.session_state[selected_key] = None

        st.button("重置已完成", key=f"fast_reset_done::{context}", on_click=_reset_done)

    return build_search_entries(records, truck_order)
