"""Dynamic system-version display, immune to stale imported-module constants.

Streamlit re-executes the main script (app.py) on every rerun/redeploy but
keeps imported modules cached in the same process, so constants computed at
import time in streamlit_component_compat (POST_V30_CHANGES count -> the
「調整 x/5」 caption) can stay stale across pushes, and a reload-based fix
only helps if the reload actually triggers in that process.

This module therefore recomputes the version from the compat *source file
on disk* every time a version-bearing caption/markdown is rendered, with an
mtime/size cache so the file is only re-parsed when it actually changes.
app.py (which always re-executes) installs these wrappers on top of
whatever st.caption/st.markdown currently are, delegating to the unwrapped
originals so a stale compat wrapper cannot rewrite the text back.
"""
from __future__ import annotations

import ast
import html
import os
from pathlib import Path
from typing import Iterable, Optional, Sequence

VERSION_BASE_GENERATION = 30
VERSION_CHANGE_THRESHOLD = 5
SYSTEM_BUILD_DATE = "2026-12-30"

_CHANGELOG_TAIL = """### 第30代｜V30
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


def version_progress(change_count: int) -> tuple[int, int]:
    """(generation, pending) — V30 baseline, every 5 adjustments +1 generation."""
    count = max(0, int(change_count))
    return (
        VERSION_BASE_GENERATION + count // VERSION_CHANGE_THRESHOLD,
        count % VERSION_CHANGE_THRESHOLD,
    )


def parse_post_v30_changes(source_text: str) -> tuple[tuple[str, str], ...]:
    """Extract the POST_V30_CHANGES literal from compat source without importing it."""
    tree = ast.parse(source_text)
    for node in tree.body:
        targets: list[ast.expr] = []
        value: Optional[ast.expr] = None
        if isinstance(node, ast.AnnAssign):
            targets, value = [node.target], node.value
        elif isinstance(node, ast.Assign):
            targets, value = list(node.targets), node.value
        if value is None:
            continue
        if any(isinstance(t, ast.Name) and t.id == "POST_V30_CHANGES" for t in targets):
            raw = ast.literal_eval(value)
            return tuple((str(date), str(text)) for date, text in raw)
    raise ValueError("POST_V30_CHANGES not found in source")


def build_changelog_md(changes: Sequence[tuple[str, str]]) -> str:
    generation, pending_count = version_progress(len(changes))
    system_version = f"V{generation}"
    next_version = f"V{generation + 1}"
    if not changes:
        head = (
            f"#### {system_version} 調整進度｜0/{VERSION_CHANGE_THRESHOLD}\n"
            f"滿 {VERSION_CHANGE_THRESHOLD} 項功能調整後升級為 {next_version}。\n"
        )
        return head + _CHANGELOG_TAIL
    parts: list[str] = []
    full_groups = len(changes) // VERSION_CHANGE_THRESHOLD
    for group_index in range(full_groups, 0, -1):
        group_generation = VERSION_BASE_GENERATION + group_index
        start = (group_index - 1) * VERSION_CHANGE_THRESHOLD
        group = changes[start : start + VERSION_CHANGE_THRESHOLD]
        parts.append(f"### 第{group_generation}代｜V{group_generation}")
        parts.append(f"**升版條件：完成 {VERSION_CHANGE_THRESHOLD} 項調整**")
        parts.append("")
        for date_text, description in group:
            parts.append(f"- {description}（{date_text}）")
        parts.append("")
        parts.append("---")
        parts.append("")
    pending = changes[full_groups * VERSION_CHANGE_THRESHOLD :]
    if pending:
        parts.append(
            f"#### {system_version} 調整進度｜{pending_count}/{VERSION_CHANGE_THRESHOLD}"
        )
        parts.append(
            f"再完成 {VERSION_CHANGE_THRESHOLD - pending_count} 項功能調整後升級為 {next_version}。"
        )
        parts.append("")
        for date_text, description in pending:
            parts.append(f"- {description}（{date_text}）")
        parts.append("")
        parts.append("---")
        parts.append("")
    return "\n".join(parts) + _CHANGELOG_TAIL


class DynamicVersion:
    """Version info recomputed from the compat source file, mtime-cached."""

    def __init__(
        self,
        source_path: str | os.PathLike,
        fallback_changes: Iterable[tuple[str, str]] = (),
    ) -> None:
        self.source_path = Path(source_path)
        self._fallback = tuple(fallback_changes)
        self._cache_key: Optional[tuple[int, int]] = None
        self._changes: tuple[tuple[str, str], ...] = self._fallback

    def changes(self) -> tuple[tuple[str, str], ...]:
        try:
            stat = self.source_path.stat()
            key = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            return self._changes or self._fallback
        if key != self._cache_key:
            try:
                parsed = parse_post_v30_changes(
                    self.source_path.read_text(encoding="utf-8")
                )
            except Exception:
                return self._changes or self._fallback
            self._changes = parsed
            self._cache_key = key
        return self._changes

    def generation_pending(self) -> tuple[int, int]:
        return version_progress(len(self.changes()))

    def system_version(self) -> str:
        return f"V{self.generation_pending()[0]}"

    def caption_text(self) -> str:
        generation, pending = self.generation_pending()
        return (
            f"系統版本：V{generation}｜第{generation}代｜"
            f"調整 {pending}/{VERSION_CHANGE_THRESHOLD}"
        )

    def badge_html(self) -> str:
        generation, _ = self.generation_pending()
        return (
            '<div id="jarvis-secret-trigger" class="dispatch-version-badge" '
            f'title="">V{generation} · 第{generation}代</div>'
        )

    def changelog_md(self) -> str:
        return build_changelog_md(self.changes())


def render_sidebar_version_caption(
    st,
    source_path: str | os.PathLike,
    *,
    fallback_changes: Iterable[tuple[str, str]] = (),
) -> str:
    """Render the sidebar version line bypassing the caption wrapper chain.

    Online evidence (2026-12-30): the badge (markdown) showed V33 while the
    sidebar caption stayed at V32 調整 2/5. The dynamic caption wrapper
    computes the right text, but if its delegate ends up being the stale
    compat wrapper (``_ORIGINAL_CAPTION`` captured while ``st.caption`` was
    already wrapped), that delegate rewrites any 「系統版本：」 text back to
    its import-time constants. The badge survives because the stale
    markdown wrapper only replaces the legacy badge marker, which the
    dynamic wrapper has already substituted.

    Rendering the freshly parsed version text through ``st.markdown``
    sidesteps every caption wrapper, so no stale delegate can rewrite it.
    A new DynamicVersion is built per call, so the text always tracks the
    compat file on disk.
    """
    text = DynamicVersion(source_path, fallback_changes).caption_text()
    st.markdown(
        '<div style="font-size:0.8rem;opacity:0.6;margin:0.25rem 0 0.75rem">'
        f"{html.escape(text)}</div>",
        unsafe_allow_html=True,
    )
    return text


_BADGE_MARKER = (
    '<div id="jarvis-secret-trigger" class="dispatch-version-badge" title="">測試版</div>'
)
_MARKER_ATTR = "_v29_dynamic_version_wrapper"


def install_dynamic_version_ui(
    st,
    source_path: str | os.PathLike,
    *,
    fallback_changes: Iterable[tuple[str, str]] = (),
    original_caption=None,
    original_markdown=None,
    original_set_page_config=None,
) -> DynamicVersion:
    """Wrap st.caption/markdown/set_page_config with file-dynamic version text.

    Safe to call on every app.py rerun: already-installed dynamic wrappers
    are detected by marker and left alone (no stacking). Delegates to the
    unwrapped originals when provided so a stale compat wrapper underneath
    cannot rewrite the corrected text back to its import-time constants.
    """
    dynamic = DynamicVersion(source_path, fallback_changes)

    if not getattr(st.caption, _MARKER_ATTR, False):
        delegate_caption = original_caption or st.caption

        def _dynamic_caption(body, *args, **kwargs):
            if isinstance(body, str) and body.strip().startswith("系統版本："):
                body = dynamic.caption_text()
            return delegate_caption(body, *args, **kwargs)

        setattr(_dynamic_caption, _MARKER_ATTR, True)
        st.caption = _dynamic_caption

    if not getattr(st.markdown, _MARKER_ATTR, False):
        delegate_markdown = original_markdown or st.markdown

        def _dynamic_markdown(body, *args, **kwargs):
            if isinstance(body, str):
                if _BADGE_MARKER in body:
                    body = body.replace(_BADGE_MARKER, dynamic.badge_html(), 1)
                stripped = body.lstrip()
                if stripped.startswith("#### V29 更新內容") or stripped.startswith(
                    "### V29 更新內容"
                ):
                    body = dynamic.changelog_md()
            return delegate_markdown(body, *args, **kwargs)

        setattr(_dynamic_markdown, _MARKER_ATTR, True)
        st.markdown = _dynamic_markdown

    if not getattr(st.set_page_config, _MARKER_ATTR, False):
        delegate_config = original_set_page_config or st.set_page_config

        def _dynamic_set_page_config(*args, **kwargs):
            page_title = kwargs.get("page_title")
            if isinstance(page_title, str) and "YouBike 智慧調度" in page_title:
                kwargs["page_title"] = (
                    f"臺東 YouBike 智慧調度｜{dynamic.system_version()}"
                )
            return delegate_config(*args, **kwargs)

        setattr(_dynamic_set_page_config, _MARKER_ATTR, True)
        st.set_page_config = _dynamic_set_page_config

    return dynamic
