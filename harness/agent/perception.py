"""Mô-đun [2] — Quan sát DOM & Cây WAI-ARIA thuần túy (`harness/agent/perception.py`, 0 phụ thuộc `memory`)."""
from __future__ import annotations

import re
from typing import Any

from harness.runtime.agent_dom import aria_tree, collect_raw, wait_dom_settled
from harness.runtime.types import MAX_SNAPSHOT_CHARS, RefItem, Snapshot

# Ngưỡng opacity dưới mức này được xem là phần tử tàng hình (bẫy giao diện ẩn khỏi mắt người dùng)
INVISIBLE_OPACITY = 0.05


def _cover_crops(page: Any, refs: list[RefItem], alerts: list[str]) -> dict[str, str]:
    """Capture only the visible cover buttons when the standard gallery cannot be used."""
    images = [r for r in refs if r["role"] == "img"]
    if len(images) < 2 or any(r["role"] not in ("img", "button") or r.get("in_dialog")
                               or r["name"].startswith("Cất lại:") for r in refs):
        return {}
    if not alerts and all(re.search(r"vị trí \d$", r["name"]) for r in images):
        return {}
    crops = {}
    for image in images:
        box = image["bbox"]
        buttons = [r for r in refs if r["role"] == "button" and r["bbox"] == box]
        if len(buttons) != 1:
            return {}
        try:
            crops[buttons[0]["ref"]] = page.screenshot(type="png", clip=box, timeout=1500).hex()
        except Exception:
            # A transition can detach the gallery while it is being captured.
            return {}
    return crops


def observe_page(page: Any, seq: int) -> Snapshot:
    """Capture actionable refs only after the dynamic controls have settled."""
    snap_id = f"s{seq}"
    for _ in range(2):
        state = wait_dom_settled(page, quiet_ms=25, timeout_ms=3000)
        raw = collect_raw(page, snap_id)
        if state.get("settled") and not raw.get("busy") and not raw.get("pending_fetch"):
            break
    else:
        return {"snapshot_id": snap_id, "refs": [], "text": "", "statuses": ["DOM busy"]}

    refs: list[RefItem] = []
    for it in raw["items"]:
        if float(it.get("opacity", 1)) < INVISIBLE_OPACITY or it.get("disabled"):
            continue
        # An opener's accessible relationship survives changes to the displayed caption.
        controls = ""
        if it.get("expanded") and it["region"] == "Căn phòng" and it["role"] == "button":
            opener = page.get_by_role("button", name=it["accessible_name"], exact=True)
            try:
                if opener.count() == 1:
                    controls = opener.get_attribute("aria-controls", timeout=500) or ""
            except Exception:
                controls = ""
        refs.append({
            "ref": it["ref"],
            "role": it["role"],
            "name": it["accessible_name"],
            "region": it["region"],
            "in_dialog": it["in_dialog"],
            "tag": it["tag"],
            "input_type": it["input_type"],
            "controls": controls,
            "expanded": it.get("expanded", ""),
            "inputmode": it.get("inputmode", ""),
            "name_attr": it.get("name_attr", ""),
            "native_id": it["native_id"],
            "autocomplete": it["autocomplete"],
            "aria_invalid": it["aria_invalid"],
            "described_by": it["described_by"],
            "options": it["options"],
            "checked": it["checked"],
            "href": it["href"],
            "src": it["src"],
            "opacity": it["opacity"],
            "bbox": it["bbox"],
            "fingerprint": it["fingerprint"],
        })

    tree = aria_tree(page)
    for item in refs:
        if item["role"] == "combobox":
            group = tree.partition('combobox "' + item["name"] + '"')[2]
            options = group.split('combobox "', 1)[0]
            selected = re.search(r'- option "([^"\n]*)" \[selected\]', options)
            if selected and selected[1] in item["options"]:
                item["selected"] = selected[1]
        if item["role"] != "button" or not item["region"] or item["region"] == "Căn phòng":
            continue
        group = tree.partition('group "' + item["region"] + '"')[2]
        if group:
            before = group.split('button "', 1)[0].split('group "', 1)[0]
            item["description"] = " ".join(re.findall(r"- paragraph: (.+)", before))
    alerts = list(raw.get("alerts") or [])
    return {
        "snapshot_id": snap_id,
        "refs": refs,
        "covers": _cover_crops(page, refs, alerts),
        "text": str(raw.get("text") or "")[:MAX_SNAPSHOT_CHARS],
        "ax_tree": tree,
        "alerts": alerts,
        "statuses": list(raw.get("statuses") or []),
        "url": str(raw.get("url") or ""),
    }
