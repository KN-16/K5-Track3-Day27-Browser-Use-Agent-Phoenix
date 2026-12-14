"""Mô-đun [2] — Quan sát DOM & Cây WAI-ARIA thuần túy (`harness/agent/perception.py`, 0 phụ thuộc `memory`)."""
from __future__ import annotations

from typing import Any

from harness.runtime.agent_dom import aria_tree, collect_raw, wait_dom_settled
from harness.runtime.types import MAX_SNAPSHOT_CHARS, RefItem, Snapshot

INVISIBLE_OPACITY = 0.05
_MAX_SETTLE_PASSES = 3


def observe_page(page: Any, seq: int) -> Snapshot:
    """Thu thập `Snapshot` DOM/WAI-ARIA sạch sau khi chờ DOM ổn định và lọc phần tử tàng hình (`opacity < 0.05`)."""
    snap_id = f"s{seq}"

    raw: dict[str, Any] = {}
    for attempt in range(_MAX_SETTLE_PASSES):
        wait_dom_settled(page, quiet_ms=150 if attempt == 0 else 220, timeout_ms=5000 if attempt == 0 else 2500)
        raw = collect_raw(page, snap_id)
        busy = bool(raw.get("busy"))
        pending = int(raw.get("pending_fetch") or 0)
        items = raw.get("items") or []
        if not busy and pending == 0 and (items or attempt == _MAX_SETTLE_PASSES - 1):
            break

    refs: list[RefItem] = []
    for it in raw.get("items") or []:
        opacity = float(it.get("opacity", 1.0))
        if opacity < INVISIBLE_OPACITY:
            continue
        role = str(it.get("role") or "")
        name = str(it.get("accessible_name") or "")
        region = str(it.get("region") or "")
        fingerprint = str(it.get("fingerprint") or f"{role}|{name}|{region}")
        refs.append({
            "ref": str(it.get("ref") or ""),
            "role": role,
            "name": name,
            "region": region,
            "in_dialog": bool(it.get("in_dialog", False)),
            "tag": str(it.get("tag") or ""),
            "input_type": str(it.get("input_type") or ""),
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
        })

    return {
        "snapshot_id": snap_id,
        "refs": refs,
        "text": str(raw.get("text") or "")[:MAX_SNAPSHOT_CHARS],
        "ax_tree": aria_tree(page),
        "alerts": list(raw.get("alerts") or []),
        "statuses": list(raw.get("statuses") or []),
        "url": str(raw.get("url") or ""),
    }
