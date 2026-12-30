"""Muse 模式：卡寶專屬的結構化調度工作台。

界面是給 AI 讀的，不是給人看的：固定欄位、JSON 輸出、最少輸入步驟。
計算規則（2026-12-28 定版）：
- 有效車數＝在站＋綁車，2.0／2.0E 分開算、不互抵；綁車預設全部解開調度。
- 一車最多 16 台；重要場站優先排入；擋車、故障第一版不處理。
- 車上排序由車頭往車尾唸：0＝一般車 2.0，1＝電動車 2.0E，最後一個是車尾。
- 車號追蹤靠車號查目前場站，截圖場站只是舊位置，永不當目前位置。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

TRUCK_CAPACITY = 16
DEPOT_NAME = "臺東維調場（大忠路30號）"


# ---------------------------------------------------------------- 純邏輯
def parse_tied_input(text: str) -> tuple[dict[str, tuple[int, int]], list[str]]:
    """每行「站名 綁車2.0 綁車2.0E」，空白／逗號／Tab 分隔。"""
    tied: dict[str, tuple[int, int]] = {}
    errors: list[str] = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = [p for p in re.split(r"[\s,，\t]+", line) if p]
        if len(parts) < 3 or not parts[-1].lstrip("-").isdigit() or not parts[-2].lstrip("-").isdigit():
            errors.append(line)
            continue
        name = " ".join(parts[:-2])
        tied[name] = (max(0, int(parts[-2])), max(0, int(parts[-1])))
    return tied, errors


def parse_station_list(text: str) -> list[str]:
    names: list[str] = []
    for raw in re.split(r"[\n,，、]+", str(text or "")):
        name = raw.strip()
        if name and name not in names:
            names.append(name)
    return names


def parse_truck_order(text: str) -> list[int]:
    """車頭往車尾：0＝一般車、1＝電動車；接受「0 0 1 1」或「0011」。"""
    return [int(ch) for ch in str(text or "") if ch in "01"]


def parse_bike_numbers(text: str) -> list[str]:
    seen: list[str] = []
    for token in re.findall(r"[0-9]{6,10}", str(text or "")):
        if token not in seen:
            seen.append(token)
    return seen


def _int_or_none(value) -> int | None:
    try:
        if value is None or (isinstance(value, float) and value != value):
            return None
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return None


def build_station_records(rows, tied=None, important=None) -> list[dict]:
    """rows: 含 場站名稱/行政區/路線區域/2.0 現況/2.0 標準/2.0E 現況/2.0E 標準/空位數 的 dict 清單。"""
    tied = tied or {}
    important_set = set(important or [])
    records = []
    for row in rows:
        name = str(row.get("場站名稱") or "").strip()
        if not name:
            continue
        cur20, std20 = _int_or_none(row.get("2.0 現況")), _int_or_none(row.get("2.0 標準")) or 0
        cur20e, std20e = _int_or_none(row.get("2.0E 現況")), _int_or_none(row.get("2.0E 標準")) or 0
        tied20, tied20e = tied.get(name, (0, 0))
        eff20 = None if cur20 is None else cur20 + tied20
        eff20e = None if cur20e is None else cur20e + tied20e
        records.append({
            "station": name,
            "district": str(row.get("行政區") or ""),
            "zone": str(row.get("路線區域") or ""),
            "std_20": std20, "cur_20": cur20, "tied_20": tied20,
            "eff_20": eff20, "diff_20": None if eff20 is None else eff20 - std20,
            "std_20e": std20e, "cur_20e": cur20e, "tied_20e": tied20e,
            "eff_20e": eff20e, "diff_20e": None if eff20e is None else eff20e - std20e,
            "empty_docks": _int_or_none(row.get("空位數")),
            "important": name in important_set,
        })
    return records


def select_shown_records(records, task_names=None, keyword: str = "", limit: int = 40) -> list[dict]:
    """開場就要有即時數可讀：預設顯示最大調度量前段＋任務站，不必先輸入。

    2026-12-29 夜班實測：舊版只顯示任務站，開場未輸入時
    MUSE_STATIONS_JSON 為 []，只能切一般分析頁交叉讀，拖慢報站。
    有關鍵字時改為站名搜尋（查特定站用）。
    """
    keyword = str(keyword or "").strip()
    if keyword:
        return [r for r in records if keyword in r["station"]]
    task = [r for r in records if r["station"] in set(task_names or [])]
    rest = [r for r in records if r not in task]
    rest.sort(key=lambda r: (
        -(abs(r["diff_20"] or 0) + abs(r["diff_20e"] or 0)),
        r["empty_docks"] if r["empty_docks"] is not None else 999,
        r["station"],
    ))
    return (task + rest)[:max(limit, len(task))]


def _unload_from_tail(order: list[int], need: dict[int, int]) -> tuple[list[int], int]:
    """從車尾卸指定車種；回傳 (卸後排列, 最多需暫移台數)。手動調整永遠允許。"""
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


def plan_trips(records, truck_order=None, capacity: int = TRUCK_CAPACITY,
               scope_names=None) -> dict:
    """依一車上限分趟（大載量站先裝箱），模擬每站上下車與車上排列。

    規劃範圍只含任務站：重要場站、有綁車輸入的站、scope_names 指定站。
    不把全市多／缺站全部排進來（2026-12-28 實測修正）。
    """
    truck_order = list(truck_order or [])
    scope = set(scope_names or [])
    selected = [
        r for r in records
        if r["important"] or r["tied_20"] > 0 or r["tied_20e"] > 0
        or r["station"] in scope
    ]
    work = []
    for r in selected:
        load20, load20e = max(0, r["diff_20"] or 0), max(0, r["diff_20e"] or 0)
        unload20, unload20e = max(0, -(r["diff_20"] or 0)), max(0, -(r["diff_20e"] or 0))
        work.append({**r, "load_20": load20, "load_20e": load20e,
                     "unload_20": unload20, "unload_20e": unload20e,
                     "net": load20 + load20e - unload20 - unload20e})
    # 重要站先排，其餘大載量先裝箱，減少趟數；趟內站序由卡寶依地理再調整。
    work.sort(key=lambda r: (not r["important"], -max(r["net"], 0)))
    bins: list[list[dict]] = []
    bin_net: list[int] = []
    initial_count = len(truck_order)
    for r in work:
        placed = False
        for i in range(len(bins)):
            start = initial_count if i == 0 else 0
            if start + bin_net[i] + max(r["net"], 0) <= capacity:
                bins[i].append(r)
                bin_net[i] += r["net"]
                placed = True
                break
        if not placed:
            bins.append([r])
            bin_net.append(r["net"])

    trips = []
    for trip_index, stations in enumerate(bins):
        order = list(truck_order) if trip_index == 0 else []
        # 本趟缺車站需要的車若車上沒有，出發前從維調場帶（放車頭側，先裝）。
        bring = {0: 0, 1: 0}
        simulated = list(order)
        for r in stations:
            for bike_type, need in ((0, r["unload_20"]), (1, r["unload_20e"])):
                have = simulated.count(bike_type)
                if have < need:
                    bring[bike_type] += need - have
                    simulated = [bike_type] * (need - have) + simulated
            simulated, _ = _unload_from_tail(simulated, {0: r["unload_20"], 1: r["unload_20e"]})
            simulated += [0] * r["load_20"] + [1] * r["load_20e"]
        order = [0] * bring[0] + [1] * bring[1] + order
        steps = []
        for pos, r in enumerate(stations):
            order, temp_move = _unload_from_tail(order, {0: r["unload_20"], 1: r["unload_20e"]})
            # 上車順序：下一站要下的車種最後裝（在車尾）。
            next_unload = stations[pos + 1] if pos + 1 < len(stations) else None
            load_types = [0] * r["load_20"] + [1] * r["load_20e"]
            if next_unload and next_unload["unload_20e"] > next_unload["unload_20"]:
                load_types.sort()          # 1（電動車）在後（車尾）
            elif next_unload and next_unload["unload_20"] > 0:
                load_types.sort(reverse=True)  # 0（一般車）在後（車尾）
            order = order + load_types
            steps.append({
                "station": r["station"], "important": r["important"],
                "load_20": r["load_20"], "load_20e": r["load_20e"],
                "unload_20": r["unload_20"], "unload_20e": r["unload_20e"],
                "load_order_tail_last": load_types,
                "temp_move_max": temp_move,
                "truck_order_after": list(order),
                "truck_count_after": len(order),
            })
        trips.append({
            "trip": trip_index + 1,
            "bring_from_depot": {"20": bring[0], "20e": bring[1]},
            "steps": steps,
            "return_to": DEPOT_NAME,
            "final_truck_count": len(order),
        })
    return {
        "capacity": capacity,
        "initial_truck_order": truck_order,
        "selected_stations": len(work),
        "total_load_20": sum(r["load_20"] for r in work),
        "total_load_20e": sum(r["load_20e"] for r in work),
        "total_unload_20": sum(r["unload_20"] for r in work),
        "total_unload_20e": sum(r["unload_20e"] for r in work),
        "trips": trips,
    }


# ---------------------------------------------------------------- 頁面
def render_muse_mode(base_df, *, configuration_type: str, shift: str,
                     live_meta=None, token: str = "", route_station_map=None) -> None:
    import streamlit as st
    import streamlit.components.v1 as components

    st.markdown("### MUSE_MODE")
    # 給使用本模式的 AI 看的操作指令：任何 AI 打開此頁，先讀這段再工作。
    st.code(
        "MUSE_AI_INSTRUCTIONS\n"
        "你是調度員的 AI 大腦，本頁是你的專屬工作台，界面給你讀、不是給人看。\n"
        "1. 即時車數自動更新，直接讀 MUSE_STATIONS_JSON（開場即有任務站＋最大調度量前段，不用先輸入；查特定站用 MUSE_FILTER），不要逐步點選查詢。\n"
        "2. 任務由主人交代：班別、配置表、重要場站、綁車地點數量、車上排序。\n"
        "   綁車是公司系統資料、只能由主人轉述，填入 MUSE_TIED_INPUT（站名 綁車2.0 綁車2.0E）。\n"
        "3. 計算：有效車數=在站+綁車，2.0/2.0E 分開不互抵；多出標準上車、缺標準下車補。\n"
        "   綁車全部解開，補滿標準後剩下的才上車。一車最多16台，規劃只含任務站。\n"
        "4. 車上排序由車頭往車尾唸：0=一般車2.0，1=電動車2.0E，最後一個是車尾、最先下車。\n"
        "   上車順序要讓下一站先下的車種在車尾；必要時暫移最多3台取第4台，手動調整永遠允許。\n"
        "5. 車號追蹤：靠車號查目前場站，截圖上的場站是舊位置、絕不當目前位置；位置變了主動通知主人。\n"
        "6. 每天從零開始：先確認班別與配置，再等主人交代當天任務，不帶前一天的狀態。\n"
        "7. 回報主人用最簡短格式，一目瞭然：\n"
        "   🚚 車上總數｜0/1台數（車尾排列）\n"
        "   ➡️ 場站 目前/標準\n"
        "   🔓 解車：數量與車種（有綁車要解時另外顯示，例：解車 0x2、1x3；沒有就不顯示這行）\n"
        "   ⬇️⬆️ 下車/上車數量與順序（例：下車 1x4 → 0x5）\n"
        "   🔢 上車排序：逐台唸出裝車順序（例：0,0,1,1,1；有上車時必顯示）\n"
        "   ✅ 結果：站上數量｜車上剩\n"
        "   ➡️ 下一站與動作\n"
        "   📝 回報簡寫：操作流程後，簡寫獨立一則訊息傳送（只放簡寫本身，方便主人複製貼上），數字=一般-電動，動作依序解（解綁）→入（解車入柱）→上/下（上下車），例：解3-3入2-1上1-2、下5-8。\n"
        "8. 維調場只有下班才回，未到下班時間不排回維調場換車；車種不對時改去收多餘車種的場站、或把車下到缺車站。\n"
        "9. 調度邏輯優先市中心場站，並以最大調度量為主要目標：優先排上下車總量大的場站與路線；但場站快滿（空柱很少）或快沒車（車數接近0）時要注意並優先處理，避免無柱可還、無車可借。\n"
        "10. 擋車、故障第一版不處理。數字有變動或不確定時明說，不捏造。",
        language="text",
    )
    tied_text = st.text_area(
        "MUSE_TIED_INPUT 每行：站名 綁車2.0 綁車2.0E",
        key="muse_tied_input", height=110,
    )
    important_text = st.text_area(
        "MUSE_IMPORTANT_INPUT 重要場站（每行一站）",
        key="muse_important_input", height=70,
    )
    truck_text = st.text_input(
        "MUSE_TRUCK_ORDER 車頭往車尾，0=一般車 1=電動車（例：0 0 1 1）",
        key="muse_truck_order",
    )
    keyword = st.text_input("MUSE_FILTER 站名關鍵字（空白=全部）", key="muse_filter")

    tied, tied_errors = parse_tied_input(tied_text)
    important = parse_station_list(important_text)
    truck_order = parse_truck_order(truck_text)
    records = build_station_records(base_df.to_dict("records"), tied=tied, important=important)
    known = {r["station"] for r in records}
    unknown_tied = [name for name in tied if name not in known]
    unknown_important = [name for name in important if name not in known]
    # 即時資料由頁面上方同步元件每分鐘自動更新，Muse 區直接讀最新 base_df，
    # 不需要為了查詢再輸入任何東西；輸入欄只放任務資料（綁車／重要站／排序）。
    task_names = [name for name in dict.fromkeys([*important, *tied]) if name in known]
    shown = select_shown_records(records, task_names=task_names, keyword=keyword)
    plan = plan_trips(records, truck_order=truck_order, scope_names=task_names)

    meta = {
        "mode": "muse",
        "configuration": configuration_type,
        "shift": shift,
        "station_count": len(records),
        "shown_count": len(shown),
        "shown_rule": "keyword search, else task stations + top dispatch volume",
        "live_fetched_at": (live_meta or {}).get("fetched_at", "") if isinstance(live_meta, dict) else "",
        "live_source_time": (live_meta or {}).get("latest_source_time", "") if isinstance(live_meta, dict) else "",
        "tied_input_errors": tied_errors,
        "unknown_tied_stations": unknown_tied,
        "unknown_important_stations": unknown_important,
        "rules": "eff=cur+tied; diff=eff-std; load=max(diff,0); unload=max(-diff,0); capacity=16",
    }
    st.markdown("#### MUSE_META_JSON")
    st.code(json.dumps(meta, ensure_ascii=False), language="json")
    st.markdown("#### MUSE_STATIONS_JSON")
    st.code(json.dumps(shown, ensure_ascii=False), language="json")
    st.markdown("#### MUSE_PLAN_JSON")
    st.code(json.dumps(plan, ensure_ascii=False), language="json")

    # ---- 車號追蹤：靠車號查目前場站（重用派工的瀏覽器查詢元件）----
    st.markdown("#### MUSE_BIKE_TRACKING")
    bike_text = st.text_area(
        "MUSE_BIKE_NUMBERS 車號（每行一台；截圖只取工作類別與車號）",
        key="muse_bike_numbers", height=70,
    )
    bike_numbers = parse_bike_numbers(bike_text)
    auto = st.checkbox("MUSE_BIKE_AUTO_REQUERY 每分鐘自動重查位置", value=True,
                       key="muse_bike_auto")
    prefix = f"muse_bike::{token}"
    now = time.time()
    last_query = float(st.session_state.get(prefix + "::last_query_at", 0) or 0)
    if bike_numbers and (
        st.button("MUSE_BIKE_QUERY 查車號目前場站", key=prefix + "::query")
        or (auto and now - last_query >= 60 and st.session_state.get(prefix + "::numbers") == bike_numbers)
        or st.session_state.get(prefix + "::numbers") != bike_numbers
    ):
        st.session_state[prefix + "::numbers"] = bike_numbers
        st.session_state[prefix + "::request"] = str(time.time_ns())
        st.session_state[prefix + "::last_query_at"] = now
    if bike_numbers:
        from work_orders import lookup_station_args
        component = components.declare_component(
            "work_order_import",
            path=str(Path(__file__).with_name("work_order_component")),
        )
        event = component(
            token=token, snapshot=[], reset_epoch=0,
            prefill_bike_numbers=bike_numbers,
            lookup_request=st.session_state.get(prefix + "::request", ""),
            **lookup_station_args(route_station_map or {}),
            key=prefix + "::component", default=None,
        )
        if isinstance(event, dict) and event.get("type") == "lookup":
            if event.get("request_id", "") == st.session_state.get(prefix + "::request", ""):
                st.session_state[prefix + "::matches"] = event.get("matches") or []
                st.session_state[prefix + "::searched"] = event.get("searched_ids") or []
        matches = st.session_state.get(prefix + "::matches") or []
        by_bike = {}
        for row in matches:
            if isinstance(row, dict) and str(row.get("bike_no") or ""):
                by_bike[str(row["bike_no"])] = row
        tracking = [{
            "bike_no": bike,
            "status": "found" if bike in by_bike else "not_found_or_searching",
            "current_station": str(by_bike.get(bike, {}).get("station_name") or ""),
            "pillar_no": str(by_bike.get(bike, {}).get("pillar_no") or ""),
            "queried_at": str(by_bike.get(bike, {}).get("queried_at") or ""),
            "note": "current_station 以車號即時查詢為準，不使用截圖場站",
        } for bike in bike_numbers]
        st.code(json.dumps(tracking, ensure_ascii=False), language="json")
