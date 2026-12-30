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
