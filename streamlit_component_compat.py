from __future__ import annotations

"""Compatibility helpers shared by the maintained entrypoint and legacy UI.

This module provides focused compatibility layers for the old-UI runtime:
1. safe Streamlit v1 component declaration for legacy ``exec()`` code;
2. centralized system-version / generation metadata and changelog rendering;
3. maintained browser interaction upgrades without rewriting the large legacy UI;
4. configuration-selection compatibility for multi-sheet / multi-zone workflows.
"""

import hashlib
import inspect
from typing import Any, Iterable

import streamlit as st
import streamlit.components.v1 as components


# ---------------------------------------------------------------------------
# System version / generation metadata
# ---------------------------------------------------------------------------
# V30 is the baseline. Five completed functional adjustments make one generation.
# Bug fixes are intentionally NOT added to POST_V30_CHANGES and therefore do not
# advance the generation counter.
VERSION_BASE_GENERATION = 30
VERSION_CHANGE_THRESHOLD = 5
POST_V30_CHANGES: tuple[tuple[str, str], ...] = (
    (
        "2026-09-07",
        "右側懸浮更新改為同時強制更新 YouBike 場站即時資料與目前 GPS 定位。",
    ),
    (
        "2026-09-07",
        "電池查詢新增每站獨立反向按鈕，可改看高於低電門檻、也就是不需要換電池的車號與柱號；反向模式套用明顯不同的綠色表格樣式避免誤判。",
    ),
    (
        "2026-09-07",
        "電池查詢第二門檻（紅色緊急門檻）預設值由 40% 調整為 69%。",
    ),
    (
        "2026-09-07",
        "進入全螢幕電量查詢時暫時隱藏右側懸浮工具與賈維斯狀態浮層，返回主畫面後自動恢復，避免手機畫面被遮擋。",
    ),
    (
        "2026-09-07",
        "按下右側懸浮更新時先記住目前頁面捲動位置；場站與 GPS 同步造成頁面重跑後自動回到原位置，不再跳回頁首。",
    ),
    (
        "2026-09-07",
        "配置類型改為可複選的選單：使用者直接選擇要載入的可見 Excel 配置頁；取消自動搭配／綁定其他區域，並移除重複的「調度區域」篩選，分析範圍直接跟配置選擇同步，行政區篩選保留。",
    ),
    (
        "2026-09-07",
        "配置類型新增「細分區域」選單：當同一張配置頁同時包含 D2、D3 等多個區域時，可再獨立勾選實際要分析的區域；一般分析、智慧調度與電池查詢都跟著細分範圍同步。",
    ),
    (
        "2026-09-22",
        "效能優化：重用電池場站配對、快取程式編譯結果、減少無關畫面變動觸發柱號排序；不變更調度規則、更新頻率或使用者資料格式。",
    ),
    (
        "2026-10-03",
        "派工照片批次辨識、核對匯入、跨班待辦與一般分析／智慧調度／優先場站聯動；逐筆完成、復原及備份。",
    ),
    (
        "2026-10-06",
        "派工新增完整車號批次找車：目前配置範圍內搜尋場站、柱號與電量，核對後加入共用派工待辦。",
    ),
    (
        "2026-10-25",
        "配置類型預設不選取任何配置頁，需由使用者手動選擇後才載入調度分析；取消全部選擇也不再自動帶回上一筆或第一筆。",
    ),
    (
        "2026-12-26",
        "排序調度鎖定本站後，建議上車順序移到「現場變數／修改實際上下車數量」區、實際數量上方；推薦階段仍保留在場站卡片，並修正完成後排列 HTML 被顯示成程式碼文字。",
    ),
    (
        "2026-12-30",
        "Muse 模式開場即顯示任務站＋最大調度量前段場站即時數，不必先輸入，MUSE_STATIONS_JSON 開場不再是空陣列。",
    ),
    (
        "2026-12-30",
        "新增極速調度模式（概念版）：結合一般分析、智慧調度、Muse 一頁工作台，首選主卡＋2 備選站，電池雙門檻首選雙顯示、備選只顯示第二門檻，?mode=fast 直達。",
    ),
    (
        "2026-12-30",
        "極速調度介面全簡化：只留狀態列、首選主卡、2 備選站與必要輸入，說明／理由／摘要拿掉；單一 HTML 渲染、跳過門檻面板與狀態條，推算只重算顯示的 3 站，操作更快。",
    ),
    (
        "2026-12-30",
        "極速調度備選站改為整卡可點選：點哪個備選站哪站直接變首選、原首選回備選列，拿掉下方「換備選站」小按鈕。",
    ),
    (
        "2026-12-30",
        "極速調度電池顯示簡化：首選雙門檻與備選第二門檻都只顯示柱號與台數，不再顯示每台車的電量百分比，門檻設定值保留。",
    ),
    (
        "2026-12-30",
        "極速調度推薦排除東大知本校區 9 站：東大歸外圍知本、市中心推薦不出現；指定重要站時仍可進推薦，手動搜尋照樣查得到。",
    ),
    (
        "2026-12-30",
        "極速調度懸浮搜尋改極速專用：全部場站即時篩選（含東大 9 站）、顯示目前／標準與下／上車，點選直接變首選主卡；「分析」懸浮鍵在極速模式不顯示（原為跳到一般分析結果區，極速頁無此區塊）。",
    ),
)

def version_progress(change_count: int) -> tuple[int, int]:
    """Return (generation, pending_count) for a POST_V30_CHANGES length.

    Counting rule (unchanged): V30 baseline, every 5 functional adjustments
    advance one generation; the remainder is the pending 調整 count.
    """
    count = max(0, int(change_count))
    return (
        VERSION_BASE_GENERATION + count // VERSION_CHANGE_THRESHOLD,
        count % VERSION_CHANGE_THRESHOLD,
    )


def changes_signature(changes: Iterable[tuple[str, str]]) -> str:
    """Content signature of the change list; changes whenever an entry is added."""
    payload = "\n".join(f"{date}\t{text}" for date, text in changes)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# Bound to the actual change-list content so any cache keyed on the version
# (module reload check in app.py, changelog, badge) refreshes when a new
# adjustment is appended instead of serving the previous count.
VERSION_CHANGES_SIGNATURE = changes_signature(POST_V30_CHANGES)
SYSTEM_GENERATION, VERSION_PENDING_CHANGE_COUNT = version_progress(len(POST_V30_CHANGES))
SYSTEM_VERSION = f"V{SYSTEM_GENERATION}"
SYSTEM_BUILD_DATE = "2026-12-30"
SYSTEM_VERSION_LABEL = f"{SYSTEM_VERSION}｜第{SYSTEM_GENERATION}代"
NEXT_SYSTEM_VERSION = f"V{SYSTEM_GENERATION + 1}"

# Display paths must not trust the import-time constants above: Streamlit
# keeps this module cached across redeploys, so they can be stale (the
# caption showed 調整 2/5 while the file already had 14 entries = 4/5).
# _DYNAMIC_VERSION re-reads POST_V30_CHANGES from this file on disk
# (mtime-cached) every time a version-bearing UI element renders.
from version_display import DynamicVersion as _DynamicVersion

_DYNAMIC_VERSION = _DynamicVersion(__file__, POST_V30_CHANGES)


def _build_post_v30_changelog() -> str:
    """Build released five-change generations plus the current pending queue."""
    if not POST_V30_CHANGES:
        return (
            f"#### {SYSTEM_VERSION} 調整進度｜0/{VERSION_CHANGE_THRESHOLD}\n"
            f"滿 {VERSION_CHANGE_THRESHOLD} 項功能調整後升級為 {NEXT_SYSTEM_VERSION}。\n"
        )

    parts: list[str] = []
    full_groups = len(POST_V30_CHANGES) // VERSION_CHANGE_THRESHOLD
    for group_index in range(full_groups, 0, -1):
        generation = VERSION_BASE_GENERATION + group_index
        start = (group_index - 1) * VERSION_CHANGE_THRESHOLD
        group = POST_V30_CHANGES[start : start + VERSION_CHANGE_THRESHOLD]
        parts.append(f"### 第{generation}代｜V{generation}")
        parts.append(f"**升版條件：完成 {VERSION_CHANGE_THRESHOLD} 項調整**")
        parts.append("")
        for date_text, description in group:
            parts.append(f"- {description}（{date_text}）")
        parts.append("")
        parts.append("---")
        parts.append("")

    pending = POST_V30_CHANGES[full_groups * VERSION_CHANGE_THRESHOLD :]
    if pending:
        parts.append(
            f"#### {SYSTEM_VERSION} 調整進度｜{len(pending)}/{VERSION_CHANGE_THRESHOLD}"
        )
        parts.append(
            f"再完成 {VERSION_CHANGE_THRESHOLD - len(pending)} 項功能調整後升級為 {NEXT_SYSTEM_VERSION}。"
        )
        parts.append("")
        for date_text, description in pending:
            parts.append(f"- {description}（{date_text}）")
        parts.append("")
        parts.append("---")
        parts.append("")
    return "\n".join(parts)


SYSTEM_CHANGELOG_MD = _build_post_v30_changelog() + """
### 第30代｜V30
**更新日期：2026-09-07**

- AI 預測正式改為 **60 分鐘後**的場站車量趨勢／估計值，並顯示信心水準與樣本數。
- AI 學習紀錄上限提升為 **50,000 筆**。
- 手機、平板、電腦共用同一個 AI 學習池，學習資料預設在背景自動同步。
- 新增共用調度員定位池：兩名使用者的有效 GPS 都可參與人工調度判定。
- 場站車量發生變化時，若調度員位於該站附近，AI 會自動標記為人工調度，避免污染自然需求學習。
- 保留人工調度手動標記，並維持自然／人工／疑似人工三類防污染機制。
- 系統版本欄位改由中央版本資料管理。
- 「更新內容」入口移至左側選單，並以「第幾代｜版本」方式保留歷代更新紀錄。
- 自 V30 起採 **每累積 5 項功能調整升 1 個版本** 的版本節奏。

---

### 第29代｜V29

- 電池查詢範圍支援 Excel 任意區域，不再限制 D1／D2／D3。
- 上傳外縣市 Excel 時，不會混入台東內建備援場站；未上傳配置時仍保留台東備援電量查詢。
- 場站即時車數改採 V29 Python Server 同步架構，降低手機隱藏元件造成的同步失敗。
- 電池查詢採 Fast Client 並行查詢與逐站回填，低電車明細依柱號排序。
- AI 班別跟隨主頁班別，並加入自然流量／人工調度／疑似人工調度分類。
- iPhone 定位改為首次直接授權後持續背景更新。
"""


# ---------------------------------------------------------------------------
# Streamlit v1 component declaration compatibility
# ---------------------------------------------------------------------------
_ORIGINAL_DECLARE_COMPONENT = components.declare_component
_ORIGINAL_COMPONENT_HTML = components.html
_COMPONENT_COMPAT_INSTALLED = False
_VERSION_UI_INSTALLED = False
_LOCATION_REFRESH_QUERY_KEY = "location_refresh"
_LOCATION_REFRESH_CONSUMED_STATE_KEY = "__v30_location_refresh_consumed__"


def _query_param_text(name: str) -> str:
    try:
        value = st.query_params.get(name)
    except Exception:
        try:
            values = st.experimental_get_query_params().get(name, [])
            value = values[0] if values else ""
        except Exception:
            value = ""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    return str(value or "").strip()


def _wrap_dispatch_geolocation_component(component):
    """Feed the floating-refresh GPS token into the background GPS component."""

    def dispatch_geolocation_component(*args, **kwargs):
        key = str(kwargs.get("key") or "")
        refresh_token = _query_param_text(_LOCATION_REFRESH_QUERY_KEY)
        consumed_token = str(
            st.session_state.get(_LOCATION_REFRESH_CONSUMED_STATE_KEY) or ""
        )
        if (
            refresh_token
            and refresh_token != consumed_token
            and key.startswith("dispatch_geolocation_background::")
        ):
            kwargs["request_token"] = refresh_token
            st.session_state[_LOCATION_REFRESH_CONSUMED_STATE_KEY] = refresh_token
        return component(*args, **kwargs)

    return dispatch_geolocation_component


def _module_safe_declare_component(
    name: str,
    path: str | None = None,
    url: str | None = None,
) -> Any:
    """Call Streamlit's original declaration from a normal imported module."""
    component = _ORIGINAL_DECLARE_COMPONENT(name=name, path=path, url=url)
    if name == "dispatch_geolocation_v3":
        return _wrap_dispatch_geolocation_component(component)
    return component


_SCROLL_KEEPER_SCRIPT = r'''
<script>
(() => {
  const win = window.parent;
  const doc = win.document;
  const GLOBAL_KEY = '__ubikeRefreshScrollKeeperV1';
  const STORAGE_PREFIX = 'ubike-refresh-scroll-v1:';
  const state = win[GLOBAL_KEY] || (win[GLOBAL_KEY] = { listenerInstalled: false });

  function storageKey() {
    try {
      const url = new URL(win.location.href);
      return STORAGE_PREFIX + url.pathname + ':' + (url.searchParams.get('base') || 'default');
    } catch (_) {
      return STORAGE_PREFIX + 'default';
    }
  }

  function scrollTargets() {
    return [
      ['scrollingElement', doc.scrollingElement],
      ['documentElement', doc.documentElement],
      ['body', doc.body],
      ['appView', doc.querySelector('[data-testid="stAppViewContainer"]')],
      ['stMain', doc.querySelector('[data-testid="stMain"]')],
      ['sectionMain', doc.querySelector('section.main')],
      ['stApp', doc.querySelector('.stApp')],
    ].filter((item, index, all) => item[1] && all.findIndex(other => other[1] === item[1]) === index);
  }

  function savePosition() {
    const snapshot = {
      at: Date.now(),
      windowX: Number(win.scrollX || 0),
      windowY: Number(win.scrollY || 0),
      targets: {},
    };
    for (const [name, target] of scrollTargets()) {
      snapshot.targets[name] = {
        top: Number(target.scrollTop || 0),
        left: Number(target.scrollLeft || 0),
      };
    }
    try {
      win.sessionStorage.setItem(storageKey(), JSON.stringify(snapshot));
    } catch (_) {}
  }

  function readPosition() {
    try {
      const raw = win.sessionStorage.getItem(storageKey());
      if (!raw) return null;
      const value = JSON.parse(raw);
      if (!value || Date.now() - Number(value.at || 0) > 30000) {
        win.sessionStorage.removeItem(storageKey());
        return null;
      }
      return value;
    } catch (_) {
      return null;
    }
  }

  function applyPosition(snapshot) {
    if (!snapshot) return;
    for (const [name, target] of scrollTargets()) {
      const saved = snapshot.targets && snapshot.targets[name];
      if (!saved) continue;
      try {
        target.scrollTop = Number(saved.top || 0);
        target.scrollLeft = Number(saved.left || 0);
      } catch (_) {}
    }
    try {
      win.scrollTo(Number(snapshot.windowX || 0), Number(snapshot.windowY || 0));
    } catch (_) {}
  }

  function restorePosition() {
    const snapshot = readPosition();
    if (!snapshot) return;
    [0, 80, 220, 500, 900, 1400].forEach(delay => {
      win.setTimeout(() => applyPosition(snapshot), delay);
    });
    win.setTimeout(() => {
      try {
        const latest = JSON.parse(win.sessionStorage.getItem(storageKey()) || 'null');
        if (latest && Number(latest.at || 0) === Number(snapshot.at || 0)) {
          win.sessionStorage.removeItem(storageKey());
        }
      } catch (_) {}
    }, 3000);
  }

  if (!state.listenerInstalled) {
    doc.addEventListener('click', event => {
      const button = event.target && event.target.closest
        ? event.target.closest('#ubike-float-tools .uft-refresh')
        : null;
      if (button) savePosition();
    }, true);
    state.listenerInstalled = true;
  }

  restorePosition();
})();
</script>
'''


def _combined_refresh_component_html(body, *args, **kwargs):
    """Apply maintained browser-side compatibility patches to legacy HTML."""
    if isinstance(body, str):
        if 'refreshUrl.searchParams.set("live_refresh", String(Date.now()));' in body:
            body = body.replace(
                'refreshUrl.searchParams.set("live_refresh", String(Date.now()));',
                'const combinedRefreshToken = String(Date.now());\n'
                '                        refreshUrl.searchParams.set("live_refresh", combinedRefreshToken);\n'
                '                        refreshUrl.searchParams.set("location_refresh", combinedRefreshToken);',
                1,
            )
            body = body.replace(
                "正在重新同步 YouBike 即時資料…",
                "正在更新場站資料與定位…",
            )

        if 'refreshButton.addEventListener("click", requestManualSync);' in body:
            if "</body>" in body:
                body = body.replace("</body>", _SCROLL_KEEPER_SCRIPT + "</body>", 1)
            else:
                body += _SCROLL_KEEPER_SCRIPT

        if "const ROOT='ubike-battery-v29-upgrade';" in body:
            body = body.replace(
                " const ROOT='ubike-battery-v29-upgrade';",
                " const ROOT='ubike-battery-v29-upgrade';\n"
                " const FLOAT_HIDE_STYLE_ID='ubike-battery-float-hide-style';\n"
                " function setBatteryModalFloatingHidden(hidden){\n"
                "   let style=doc.getElementById(FLOAT_HIDE_STYLE_ID);\n"
                "   if(!style){style=doc.createElement('style');style.id=FLOAT_HIDE_STYLE_ID;style.textContent='html.ubike-battery-modal-open #ubike-float-tools,html.ubike-battery-modal-open #jarvis-voice-indicator{display:none!important;}';doc.head.appendChild(style);}\n"
                "   doc.documentElement.classList.toggle('ubike-battery-modal-open',Boolean(hidden));\n"
                " }",
                1,
            )
            if "function open(){const root=ensure(),page=root.querySelector('#ub-v29-page'),fab=root.querySelector('#ub-v29-fab');fab.style.display='none';" in body:
                body = body.replace(
                    "function open(){const root=ensure(),page=root.querySelector('#ub-v29-page'),fab=root.querySelector('#ub-v29-fab');fab.style.display='none';",
                    "function open(){const root=ensure(),page=root.querySelector('#ub-v29-page'),fab=root.querySelector('#ub-v29-fab');setBatteryModalFloatingHidden(true);fab.style.display='none';",
                    1,
                )
            else:
                body = body.replace(
                    "function open(){const root=ensure(),page=root.querySelector('#ub-v29-page');root.querySelector('#ub-v29-fab').style.display='none';",
                    "function open(){const root=ensure(),page=root.querySelector('#ub-v29-page');setBatteryModalFloatingHidden(true);root.querySelector('#ub-v29-fab').style.display='none';",
                    1,
                )
            body = body.replace(
                "doc.body.style.overflow=root._bodyOverflow||'';reverseStations.clear();}",
                "doc.body.style.overflow=root._bodyOverflow||'';setBatteryModalFloatingHidden(false);reverseStations.clear();}",
                1,
            )

    return _ORIGINAL_COMPONENT_HTML(body, *args, **kwargs)


def install_component_declare_compat() -> None:
    """Install once for all legacy v1 component declarations and refresh HTML."""
    global _COMPONENT_COMPAT_INSTALLED
    if _COMPONENT_COMPAT_INSTALLED:
        return
    components.declare_component = _module_safe_declare_component
    components.html = _combined_refresh_component_html
    _COMPONENT_COMPAT_INSTALLED = True


# ---------------------------------------------------------------------------
# Version / changelog / configuration UI compatibility
# ---------------------------------------------------------------------------
_ORIGINAL_SET_PAGE_CONFIG = st.set_page_config
_ORIGINAL_CAPTION = st.caption
_ORIGINAL_MARKDOWN = st.markdown
_ORIGINAL_POPOVER = getattr(st, "popover", None)
_ORIGINAL_SELECTBOX = st.selectbox
_ORIGINAL_MULTISELECT = st.multiselect


def _set_caller_version_globals() -> None:
    """Promote the exec() legacy globals to the current maintained version."""
    frame = inspect.currentframe()
    try:
        caller = frame.f_back.f_back if frame and frame.f_back else None
        if caller is None:
            return
        namespace = caller.f_globals
        namespace["APP_VERSION"] = _DYNAMIC_VERSION.system_version()
        namespace["APP_VERSION_NAME"] = _DYNAMIC_VERSION.system_version()
        namespace["APP_BUILD_DATE"] = SYSTEM_BUILD_DATE
    finally:
        del frame


def _versioned_set_page_config(*args, **kwargs):
    _set_caller_version_globals()
    page_title = kwargs.get("page_title")
    if isinstance(page_title, str) and "YouBike 智慧調度" in page_title:
        kwargs["page_title"] = (
            f"臺東 YouBike 智慧調度｜{_DYNAMIC_VERSION.system_version()}"
        )
    return _ORIGINAL_SET_PAGE_CONFIG(*args, **kwargs)


def _versioned_caption(body, *args, **kwargs):
    if isinstance(body, str) and body.strip().startswith("系統版本："):
        body = _DYNAMIC_VERSION.caption_text()
    return _ORIGINAL_CAPTION(body, *args, **kwargs)


def _replace_legacy_version_badge(body: str) -> str:
    marker = '<div id="jarvis-secret-trigger" class="dispatch-version-badge" title="">測試版</div>'
    if marker in body:
        body = body.replace(marker, _DYNAMIC_VERSION.badge_html(), 1)
    return body


def _versioned_markdown(body, *args, **kwargs):
    if isinstance(body, str):
        body = _replace_legacy_version_badge(body)
        stripped = body.lstrip()
        if stripped.startswith("#### V29 更新內容") or stripped.startswith("### V29 更新內容"):
            body = _DYNAMIC_VERSION.changelog_md()
    return _ORIGINAL_MARKDOWN(body, *args, **kwargs)


def _versioned_popover(label, *args, **kwargs):
    """Move the legacy update-content popover into the left sidebar."""
    if str(label or "").strip() == "更新內容":
        sidebar_popover = getattr(st.sidebar, "popover", None)
        if callable(sidebar_popover):
            return sidebar_popover("📋 更新內容", *args, **kwargs)
        return st.sidebar.expander("📋 更新內容", expanded=False)
    if callable(_ORIGINAL_POPOVER):
        return _ORIGINAL_POPOVER(label, *args, **kwargs)
    return st.expander(str(label), expanded=False)


def _as_option_list(options: Iterable[Any]) -> list[Any]:
    try:
        return list(options)
    except TypeError:
        return []


def _legacy_exec_globals() -> dict[str, Any] | None:
    """Find the top-level legacy_ui exec frame that called a Streamlit wrapper."""
    frame = inspect.currentframe()
    try:
        caller = frame.f_back if frame else None
        for _ in range(10):
            if caller is None:
                break
            namespace = caller.f_globals
            if (
                "visible_configuration_sheet_names" in namespace
                and "build_long_distance_status_dataframe" in namespace
                and "normalize_dispatch_zone" in namespace
            ):
                return namespace
            caller = caller.f_back
    finally:
        del frame
    return None


def _selected_configuration_options_factory(
    selected_sheets: tuple[str, ...],
    selected_zones: tuple[str, ...],
    normalize_dispatch_zone,
):
    """Return only explicitly selected sheets; never auto-bind other pages."""
    selected_zone_set = set(selected_zones)

    def build_selected_configuration_options(
        options: list[tuple[str, str]],
        _selected_sheet: str,
        companion_overrides: dict[str, str] | None = None,
    ) -> list[tuple[str, str]]:
        del companion_overrides
        output: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for wanted_sheet in selected_sheets:
            for sheet_name, route in options:
                if str(sheet_name) != wanted_sheet:
                    continue
                zone = normalize_dispatch_zone(route)
                if zone not in selected_zone_set:
                    continue
                pair_key = (str(sheet_name), str(route))
                if pair_key in seen:
                    continue
                seen.add(pair_key)
                output.append((sheet_name, route))
        return output

    return build_selected_configuration_options


def _configuration_multiselect(label, options, *args, **kwargs):
    option_list = _as_option_list(options)
    if not option_list:
        return _ORIGINAL_SELECTBOX(label, option_list, *args, **kwargs)

    legacy_key = str(kwargs.get("key") or "configuration_type")
    # Use a fresh widget key to discard selections previously inserted by the
    # legacy auto-first-item behavior, without resetting intentional later picks.
    multi_key = f"{legacy_key}::multi_manual_v1"
    valid_text = [str(item) for item in option_list]

    existing_multi = st.session_state.get(multi_key)
    if isinstance(existing_multi, (list, tuple)):
        default_selected = [str(item) for item in existing_multi if str(item) in valid_text]
    else:
        default_selected = []

    help_text = kwargs.get("help")
    selected = _ORIGINAL_MULTISELECT(
        "配置類型",
        valid_text,
        default=default_selected,
        key=multi_key,
        help=(
            "可同時選擇多張 Excel 顯示中的配置頁。你選哪幾張，系統就只分析那些頁所包含的調度區域；不再自動綁定其他配置。"
            + (f"\n\n{help_text}" if help_text else "")
        ),
        placeholder="選擇要載入的配置",
    )

    # Never silently select a configuration. Downstream dispatch code requires
    # a real selected sheet, so hold analysis until the user chooses one.
    selected = [str(item) for item in selected if str(item) in valid_text]
    if not selected:
        st.session_state[legacy_key] = None
        scope_key = f"__v31_selected_configuration_sheets__::{legacy_key}"
        st.session_state[scope_key] = ()
        st.info("請先自行選擇配置類型，選擇後才會載入對應的場站與調度分析。")
        st.stop()

    namespace = _legacy_exec_globals()
    selected_zones: list[str] = []
    if namespace is not None:
        legacy_options = namespace.get("options", [])
        normalize = namespace.get("normalize_dispatch_zone")
        original_zones = tuple(namespace.get("ALL_DISPATCH_ZONES", ()))
        selected_set = set(selected)
        if callable(normalize):
            covered_set = {
                normalize(route)
                for sheet_name, route in legacy_options
                if str(sheet_name) in selected_set and normalize(route)
            }
            covered_zones = [zone for zone in original_zones if zone in covered_set]
            for sheet_name, route in legacy_options:
                if str(sheet_name) not in selected_set:
                    continue
                zone = normalize(route)
                if zone and zone not in covered_zones:
                    covered_zones.append(zone)

            if len(covered_zones) > 1:
                zone_signature = "｜".join(selected)
                zone_key = f"{multi_key}::fine_zones::{zone_signature}"
                existing_zone_selection = st.session_state.get(zone_key)
                if isinstance(existing_zone_selection, (list, tuple)):
                    zone_default = [
                        str(zone)
                        for zone in existing_zone_selection
                        if str(zone) in covered_zones
                    ]
                else:
                    zone_default = list(covered_zones)
                if not zone_default:
                    zone_default = list(covered_zones)

                selected_zones = _ORIGINAL_MULTISELECT(
                    "細分區域",
                    covered_zones,
                    default=zone_default,
                    key=zone_key,
                    help=(
                        "當同一張配置表同時包含多個區域時，可在這裡再細分。"
                        "例如「115 D2、D3 平假日」可只選 D2、只選 D3，或 D2＋D3。"
                        "若全部取消，系統會暫時視為全部區域，避免分析範圍變成空白。"
                    ),
                    placeholder="選擇實際要分析的區域",
                )
                selected_zones = [
                    str(zone) for zone in selected_zones if str(zone) in covered_zones
                ]
                if not selected_zones:
                    selected_zones = list(covered_zones)
                    st.caption("細分區域未選擇時，暫時使用目前配置內的全部區域。")
            else:
                selected_zones = list(covered_zones)

            if selected_zones:
                namespace["ALL_DISPATCH_ZONES"] = tuple(selected_zones)
                namespace["build_configuration_options_for_sheet"] = (
                    _selected_configuration_options_factory(
                        tuple(selected),
                        tuple(selected_zones),
                        normalize,
                    )
                )

                original_context_strip = namespace.get("render_context_strip")
                if callable(original_context_strip):
                    selected_route_label = (
                        f"{'＋'.join(selected)}｜{'／'.join(selected_zones)}"
                    )

                    def render_selected_context_strip(*context_args, **context_kwargs):
                        if context_args:
                            context_args = (selected_route_label, *context_args[1:])
                        else:
                            context_kwargs["route"] = selected_route_label
                        return original_context_strip(*context_args, **context_kwargs)

                    namespace["render_context_strip"] = render_selected_context_strip

    representative = selected[0]
    st.session_state[legacy_key] = representative
    scope_key = f"__v31_selected_configuration_sheets__::{legacy_key}"
    st.session_state[scope_key] = tuple(selected)
    if selected_zones:
        st.session_state[f"{scope_key}::zones"] = tuple(selected_zones)
    return representative


def _versioned_selectbox(label, options, *args, **kwargs):
    label_text = str(label or "").strip()

    if label_text == "配置類型":
        return _configuration_multiselect(label, options, *args, **kwargs)

    if label_text.endswith("搭配配置"):
        option_list = _as_option_list(options)
        if not option_list:
            return None
        return option_list[0]

    if label_text == "調度區域":
        option_list = _as_option_list(options)
        if "全部" in option_list:
            return "全部"
        return option_list[0] if option_list else None

    return _ORIGINAL_SELECTBOX(label, options, *args, **kwargs)


def install_version_ui_compat() -> None:
    """Install current version, changelog and maintained UI wrappers."""
    global _VERSION_UI_INSTALLED
    if _VERSION_UI_INSTALLED:
        return
    st.set_page_config = _versioned_set_page_config
    st.caption = _versioned_caption
    st.markdown = _versioned_markdown
    st.selectbox = _versioned_selectbox
    if callable(_ORIGINAL_POPOVER):
        st.popover = _versioned_popover
    _VERSION_UI_INSTALLED = True


install_version_ui_compat()

