"""Mô-đun [2] — Quan sát DOM & Cây WAI-ARIA thuần túy (`harness/agent/perception.py`, 0 phụ thuộc `memory`)."""
from __future__ import annotations

import re
from typing import Any

from harness.runtime.agent_dom import aria_tree, collect_raw, wait_dom_settled
from harness.runtime.types import MAX_SNAPSHOT_CHARS, RefItem, Snapshot

INVISIBLE_OPACITY = 0.05
_MAX_SETTLE_PASSES = 3


def _unquote_yaml_text(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        s = s[1:-1]
    return s.replace('\\"', '"').strip()


def _enrich_from_aria_tree(refs: list[RefItem], tree: str) -> None:
    """Bổ sung `selected` (combobox) và `description` (đoạn `<p>` trong `<fieldset>`) từ `ax_tree`."""
    if not tree:
        return
    for item in refs:
        role = item.get("role")
        name = str(item.get("name") or "")
        if role == "combobox" and name:
            m_cb = re.search(rf'combobox\s+"{re.escape(name)}"', tree)
            if m_cb:
                after = tree[m_cb.end():]
                block = re.split(r'\bcombobox\s+"', after, maxsplit=1)[0]
                m_sel = re.search(r'-\s*option\s+"([^"\n]*)"\s*\[selected\]', block)
                if not m_sel:
                    m_sel = re.search(r"-\s*'option\s+\"([^\"\n]*)\"'\s*\[selected\]", block)
                sel_val = _unquote_yaml_text(m_sel.group(1)) if m_sel else ""
                opts = list(item.get("options") or [])
                item["selected"] = sel_val if (not opts or sel_val in opts) else ""  # type: ignore[typeddict-unknown-key]
        elif role == "button":
            region = str(item.get("region") or "")
            if region and region != "Căn phòng":
                m_grp = re.search(rf'group\s+"{re.escape(region)}"', tree)
                if m_grp:
                    after = tree[m_grp.end():]
                    before = re.split(r'\b(?:button|group)\s+"', after, maxsplit=1)[0]
                    paras = re.findall(r"-\s*paragraph:\s*(.+)", before)
                    if paras:
                        cleaned = [_unquote_yaml_text(p) for p in paras if _unquote_yaml_text(p)]
                        if cleaned:
                            item["description"] = " ".join(cleaned)  # type: ignore[typeddict-unknown-key]


def _read_aria_controls(page: Any, it: dict[str, Any]) -> str:
    """Đọc thuộc tính WAI-ARIA chuẩn `aria-controls` cho nút mở bảng đồ vật trong phòng (0 đọc `data-*`)."""
    if not it.get("expanded") or it.get("region") != "Căn phòng" or it.get("role") != "button":
        return ""
    name = str(it.get("accessible_name") or "")
    if not name or not hasattr(page, "get_by_role"):
        return ""
    try:
        opener = page.get_by_role("button", name=name, exact=True)
        if opener.count() == 1:
            return str(opener.get_attribute("aria-controls", timeout=400) or "")
    except Exception:  # noqa: BLE001
        return ""
    return ""


def observe_page(page: Any, seq: int) -> Snapshot:
    """Thu thập `Snapshot` DOM/WAI-ARIA sạch sau khi chờ DOM ổn định và lọc phần tử tàng hình (`opacity < 0.05`)."""
    snap_id = f"s{seq}"

    raw: dict[str, Any] = {}
    for attempt in range(_MAX_SETTLE_PASSES):
        wait_dom_settled(page, quiet_ms=110 if attempt == 0 else 180, timeout_ms=5000 if attempt == 0 else 3000)
        raw = collect_raw(page, snap_id)
        busy = bool(raw.get("busy"))
        pending = int(raw.get("pending_fetch") or 0)
        items = raw.get("items") or []
        if not busy and pending == 0 and (items or attempt == _MAX_SETTLE_PASSES - 1):
            break

    refs: list[RefItem] = []
    for it in raw.get("items") or []:
        opacity = float(it.get("opacity", 1.0))
        if opacity < INVISIBLE_OPACITY or it.get("disabled"):
            continue
        role = str(it.get("role") or "")
        name = str(it.get("accessible_name") or "")
        region = str(it.get("region") or "")
        fingerprint = str(it.get("fingerprint") or f"{role}|{name}|{region}")
        ref_item: dict[str, Any] = {
            "ref": str(it.get("ref") or ""),
            "role": role,
            "name": name,
            "region": region,
            "in_dialog": bool(it.get("in_dialog", False)),
            "tag": str(it.get("tag") or ""),
            "input_type": str(it.get("input_type") or ""),
            "name_attr": str(it.get("name_attr") or ""),
            "inputmode": str(it.get("inputmode") or ""),
            "expanded": str(it.get("expanded") or ""),
            "controls": _read_aria_controls(page, it),
            "native_id": str(it.get("native_id") or ""),
            "autocomplete": str(it.get("autocomplete") or ""),
            "aria_invalid": bool(it.get("aria_invalid", False)),
            "described_by": str(it.get("described_by") or ""),
            "options": list(it.get("options") or []),
            "checked": it.get("checked"),
            "href": str(it.get("href") or ""),
            "src": str(it.get("src") or ""),
            "opacity": opacity,
            "bbox": dict(it.get("bbox") or {"x": 0, "y": 0, "width": 0, "height": 0}),
            "fingerprint": fingerprint,
        }
        refs.append(ref_item)  # type: ignore[arg-type]

    tree = aria_tree(page)
    _enrich_from_aria_tree(refs, tree)

    return {
        "snapshot_id": snap_id,
        "refs": refs,
        "text": str(raw.get("text") or "")[:MAX_SNAPSHOT_CHARS],
        "ax_tree": tree,
        "alerts": list(raw.get("alerts") or []),
        "statuses": list(raw.get("statuses") or []),
        "url": str(raw.get("url") or ""),
    }
