"""版本計數／快取簽章與 ?mode= 深連結套用邏輯測試。

streamlit_component_compat 在 import 時會包裝 st.* 函數，本機測試環境
沒有 streamlit，先塞最小 stub 再 import，只測純邏輯部分。
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _install_streamlit_stub():
    if "streamlit" in sys.modules:
        return
    st = types.ModuleType("streamlit")
    for name in ("set_page_config", "caption", "markdown", "selectbox", "popover", "multiselect"):
        setattr(st, name, lambda *args, **kwargs: None)
    st.sidebar = types.SimpleNamespace(popover=lambda *a, **k: None)
    st.session_state = {}
    st.query_params = {}
    components = types.ModuleType("streamlit.components")
    components_v1 = types.ModuleType("streamlit.components.v1")
    components_v1.declare_component = lambda *a, **k: None
    components_v1.html = lambda *a, **k: None
    components.v1 = components_v1
    st.components = components
    sys.modules["streamlit"] = st
    sys.modules["streamlit.components"] = components
    sys.modules["streamlit.components.v1"] = components_v1


_install_streamlit_stub()

import streamlit_component_compat as compat
from fast_mode import resolve_query_mode
from version_display import (
    DynamicVersion,
    install_dynamic_version_ui,
    render_sidebar_version_caption,
)


def test_version_progress_formula():
    # V30 基底、每 5 項升一代；14 筆 -> V32 調整 4/5（線上曾誤顯示 2/5）。
    assert compat.version_progress(0) == (30, 0)
    assert compat.version_progress(12) == (32, 2)
    assert compat.version_progress(13) == (32, 3)
    assert compat.version_progress(14) == (32, 4)
    assert compat.version_progress(15) == (33, 0)


def test_current_version_constants_match_change_list():
    generation, pending = compat.version_progress(len(compat.POST_V30_CHANGES))
    assert compat.SYSTEM_GENERATION == generation
    assert compat.VERSION_PENDING_CHANGE_COUNT == pending
    assert compat.SYSTEM_VERSION == f"V{generation}"


def test_changes_signature_tracks_content():
    entries = compat.POST_V30_CHANGES
    assert compat.VERSION_CHANGES_SIGNATURE == compat.changes_signature(entries)
    # 新增一筆調整 -> 簽章必須改變，快取鍵才會跟著刷新。
    extended = entries + (("2026-12-31", "下一項功能調整"),)
    assert compat.changes_signature(extended) != compat.changes_signature(entries)
    # 同筆數但內容不同也要不同。
    altered = entries[:-1] + (("2026-12-30", "改過的說明"),)
    assert compat.changes_signature(altered) != compat.changes_signature(entries)


def test_query_mode_first_apply():
    mode, applied = resolve_query_mode("fast", None)
    assert mode == "極速調度"
    assert applied == "fast"
    mode, applied = resolve_query_mode("muse", None)
    assert mode == "Muse"
    assert applied == "muse"


def test_query_mode_manual_switch_not_bounced_back():
    # 已套用 fast、使用者手動切走後，網址仍帶 ?mode=fast 也不再切換。
    mode, applied = resolve_query_mode("fast", "fast")
    assert mode is None
    assert applied == "fast"


def test_query_mode_changed_value_applies_again():
    mode, applied = resolve_query_mode("muse", "fast")
    assert mode == "Muse"
    assert applied == "muse"
    mode, applied = resolve_query_mode("fast", "muse")
    assert mode == "極速調度"
    assert applied == "fast"


def test_query_mode_absent_or_unknown_does_not_interfere():
    assert resolve_query_mode(None, "fast") == (None, None)
    assert resolve_query_mode("", None) == (None, None)
    assert resolve_query_mode("unknown", "fast") == (None, None)
    # 參數消失後重新帶入同值，要能再套用。
    mode, applied = resolve_query_mode("fast", None)
    assert mode == "極速調度"


def _write_compat_source(path, entry_count):
    entries = ",\n".join(
        f'    ("2026-12-30", "調整 {i}")' for i in range(entry_count)
    )
    path.write_text(
        f"POST_V30_CHANGES = (\n{entries},\n)\n", encoding="utf-8"
    )


def test_dynamic_version_ignores_stale_module_constants(tmp_path):
    # 線上情境：模組常數停在 12 筆（調整 2/5），檔案已是 14 筆（4/5）。
    source = tmp_path / "streamlit_component_compat.py"
    _write_compat_source(source, 14)
    stale_fallback = tuple(("2026-09-07", f"舊 {i}") for i in range(12))
    dynamic = DynamicVersion(source, stale_fallback)
    assert dynamic.caption_text() == "系統版本：V32｜第32代｜調整 4/5"
    assert "V32 · 第32代" in dynamic.badge_html()
    assert "調整進度｜4/5" in dynamic.changelog_md()


def test_dynamic_version_tracks_file_changes_without_reinstall(tmp_path):
    source = tmp_path / "streamlit_component_compat.py"
    _write_compat_source(source, 14)
    dynamic = DynamicVersion(source, ())
    assert dynamic.generation_pending() == (32, 4)
    _write_compat_source(source, 15)
    assert dynamic.generation_pending() == (33, 0)
    assert dynamic.caption_text() == "系統版本：V33｜第33代｜調整 0/5"


def test_dynamic_wrapper_overrides_stale_compat_wrapper(tmp_path):
    # st.caption 已被舊 compat wrapper 佔住（會改回 2/5）時，
    # app.py 安裝的動態 wrapper 委派原始函數，顯示仍須是 4/5。
    source = tmp_path / "streamlit_component_compat.py"
    _write_compat_source(source, 14)
    shown = []

    def original_caption(body, *args, **kwargs):
        shown.append(body)

    def stale_caption(body, *args, **kwargs):
        if isinstance(body, str) and body.strip().startswith("系統版本："):
            body = "系統版本：V32｜第32代｜調整 2/5"
        return original_caption(body, *args, **kwargs)

    fake_st = types.SimpleNamespace(
        caption=stale_caption,
        markdown=lambda body, *a, **k: shown.append(body),
        set_page_config=lambda *a, **k: shown.append(k.get("page_title")),
    )
    install_dynamic_version_ui(
        fake_st, source, original_caption=original_caption
    )
    fake_st.caption("系統版本：V29 正式完整版")
    assert shown[-1] == "系統版本：V32｜第32代｜調整 4/5"
    # 非版本 caption 原樣委派；重複安裝不疊 wrapper。
    fake_st.caption("一般說明")
    assert shown[-1] == "一般說明"
    first_wrapper = fake_st.caption
    install_dynamic_version_ui(
        fake_st, source, original_caption=original_caption
    )
    assert fake_st.caption is first_wrapper
    # badge 與 changelog 也走動態值。
    fake_st.markdown(
        '<div id="jarvis-secret-trigger" class="dispatch-version-badge" title="">測試版</div>'
    )
    assert "V32 · 第32代" in shown[-1]
    fake_st.markdown("#### V29 更新內容")
    assert "調整進度｜4/5" in shown[-1]


def test_sidebar_version_caption_bypasses_stale_caption_wrapper(tmp_path):
    # 線上情境（2026-12-30）：檔案已 15 筆（V33 調整 0/5）、badge 已 V33，
    # 但左側 caption 仍被舊 wrapper（常數停在 12 筆）改回 V32 調整 2/5。
    # sidebar 改走 render_sidebar_version_caption 直接渲染，必須顯示 V33 0/5，
    # 且完全不經過 st.caption。
    source = tmp_path / "streamlit_component_compat.py"
    _write_compat_source(source, 15)
    stale_fallback = tuple(("2026-09-07", f"舊 {i}") for i in range(12))
    caption_calls = []
    markdown_calls = []

    def stale_caption(body, *args, **kwargs):
        caption_calls.append(body)
        return "系統版本：V32｜第32代｜調整 2/5"

    fake_st = types.SimpleNamespace(
        caption=stale_caption,
        markdown=lambda body, *a, **k: markdown_calls.append((body, k)),
    )
    text = render_sidebar_version_caption(
        fake_st, source, fallback_changes=stale_fallback
    )
    assert text == "系統版本：V33｜第33代｜調整 0/5"
    assert caption_calls == []
    assert len(markdown_calls) == 1
    body, kwargs = markdown_calls[0]
    assert "系統版本：V33｜第33代｜調整 0/5" in body
    assert "調整 2/5" not in body
    assert kwargs.get("unsafe_allow_html") is True
