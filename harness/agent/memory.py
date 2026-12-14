"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.agent.helpers import active_panel, field_for
from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def _read_closeup(snapshot: Snapshot, memory: dict[str, Any], step: int) -> None:
    text = snapshot.get("text", "")
    refs = snapshot.get("refs", [])
    close = next((r for r in refs if r["name"].startswith("Cất lại:")), None)
    title = close["name"] if close else ""
    body = text.split("✕ Cất lại")[-1].strip()
    panel = active_panel(refs)
    tree = snapshot.get("ax_tree", "")
    wallet = panel == "wallet" or (not panel and (re.search(r"thẻ ví thành viên|khay ví", title, re.I)
              or any(r["name"].startswith("Copy tài khoản nhận cọc") for r in refs)))
    if panel == "slip" or (close and re.search(r"lấy giúp|tìm giúp|nhờ bạn|rút giúp", body, re.I)):
        paragraphs = [p.strip() for p in body.split("\n\n") if p.strip()]
        if paragraphs:
            memory["request"] = "\n".join(paragraphs)
    elif close and (panel == "rules" or "- listitem" in tree):
        memory["policy"] = body
    elif close and not wallet and (panel == "dossier" or "- definition:" in tree):
        memory["record"] = body

    digit = re.search(r"(?:ngăn kệ số|số ngăn kệ|mã ngăn kệ)\s*:?\s*(\d)\b", body, re.I)
    if digit:
        _put_verified(memory, "drawer_digit", digit[1], durability="ephemeral",
                      step=step, channel="dom_text", exact_text=digit[0])

    # Bind the two amounts to their labels. The wallet balance is not the deposit.
    if not wallet:
        return
    recipients = list(re.finditer(
        r"tài khoản nhận (?:tiền )?cọc[^\n:]*?[:\s]+(TK-[A-Z0-9-]+?)(?=Copy|\s|$)", body, re.I))
    if not recipients and any(r["name"].startswith("Copy tài khoản nhận cọc") for r in refs):
        recipients = list(re.finditer(r"^([A-Z0-9]+(?:[-_][A-Z0-9]+)*)\s*Copy\s*$", body, re.M))
    amounts = list(re.finditer(
        r"(?:mức|số tiền) (?:đặt )?cọc(?: quy định| bắt buộc)?[\s:]+(\d[\d., ]*)\s*(?:đ|VND)", body, re.I))
    if len(recipients) != 1 or len(amounts) != 1:
        return
    receiver, amount = recipients[0], amounts[0]
    _put_verified(memory, "wallet_receiver", receiver[1], durability="durable",
                  step=step, channel="dom_text", exact_text=receiver[0])
    _put_verified(memory, "deposit_amount", re.sub(r"\D", "", amount[1]), durability="durable",
                  step=step, channel="dom_text", exact_text=amount[0])


def _read_stamp(snapshot: Snapshot, memory: dict[str, Any], step: int, changed: bool) -> None:
    text = snapshot.get("text", "")
    status = " ".join(snapshot.get("statuses", []))
    confirmed = re.search(r"(?:ấn bản đang cầm|xác nhận ấn bản)\s*:?\s*(LC-\d+)\b",
                          text + "\n" + status, re.I)
    history = memory["tried_actions_log"]
    last = history[-1] if history else {}
    candidate = next((h for h in memory["unverified_hypotheses"]
                      if h.get("key") == "selected_stamp"), None)
    unlocked = last.get("ok") and last.get("action_type") == "click_ref" and re.search(
        r"^Mở chốt", last.get("name", ""), re.I)
    if confirmed and re.search(r"đã mở|đã được mở", text + "\n" + status, re.I):
        stamp = confirmed[1]
        evidence = confirmed[0]
        channel = "dom_text" if evidence in text else "status"
    elif changed and candidate and unlocked:
        # The runner advances before the old room can be observed again.
        stamp = candidate["value"]
        evidence = last.get("fingerprint", last["name"]) + " → room_changed"
        channel = "action_result"
    elif candidate and unlocked and snapshot.get("alerts"):
        memory.setdefault("rejected_stamps", []).append(candidate["value"])
        memory["unverified_hypotheses"].remove(candidate)
        return
    else:
        stamp_match = re.search(r"\bLC-\d{2}\b", text)
        preview = any(r["role"] == "img" and "cận cảnh" in r["name"].casefold()
                      for r in snapshot.get("refs", []))
        if stamp_match and (preview or re.search(r"cận cảnh|gáy sách|gáy ấn bản", text, re.I)):
            _put_unverified(memory, "selected_stamp", stamp_match[0], step=step)
        return
    _put_verified(memory, "selected_stamp", stamp, durability="durable", step=step,
                  channel=channel, exact_text=evidence)
    memory["unverified_hypotheses"][:] = [
        h for h in memory["unverified_hypotheses"] if h.get("key") != "selected_stamp"
    ]


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Keep displayed clues separate from the verified payment fields."""
    ensure_memory_structure(memory)
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)
    _read_stamp(snapshot, memory, step, events["room_changed"])
    if events["room_changed"]:
        for key in ("form", "drawer_digit"):
            memory["verified_facts"].pop(key, None)
        for key in ("record", "policy", "request", "rejected_stamps", "excluded_slot",
                    "panel_roles", "visited", "active_context", "attempts", "planner_calls",
                    "policy_line", "rejected_pairs", "seen_covers", "last_confirm", "repair_pair",
                    "login_fields"):
            memory.pop(key, None)
    _learn_panel(snapshot, memory)
    _read_closeup(snapshot, memory, step)

    invalid = any(r.get("aria_invalid") for r in snapshot.get("refs", []))
    payment_form = any(field_for(r) in ("receiver", "artifact_stamp", "pay")
                       for r in snapshot.get("refs", []))
    if payment_form and (events["alert_appeared"] or events["form_rebuilt"] or snapshot.get("alerts") or invalid):
        _put_verified(memory, "form", "incomplete", step=step, durability="ephemeral",
                      channel="action_result", status="needs_reverify")
    if any(re.search(r"đã (?:điền|hoàn tất).*đầy đủ", s, re.I) for s in snapshot.get("statuses", [])):
        memory["verified_facts"].pop("form", None)
    return memory


def _learn_panel(snapshot: Snapshot, memory: dict[str, Any]) -> None:
    """Associate an opener with what it actually revealed, even with unfamiliar captions."""
    refs = snapshot.get("refs", [])
    roles = memory.setdefault("panel_roles", {})
    tree = snapshot.get("ax_tree", "")
    close = next((r for r in refs if r["name"].startswith("Cất lại:")), None)
    if close:
        current = next((r for r in refs if r.get("expanded") == "true" and r.get("controls")), None)
        title = current["name"] if current else close["name"].split(":", 1)[1].strip()
        visited = memory.setdefault("visited", [])
        if title not in visited:
            visited.append(title)
        fields = {field_for(r) for r in refs}
        labels = "\n".join(r["name"] for r in refs if r.get("region") != "Căn phòng")
        if "password" in fields:
            roles[title] = "kiosk"
        elif fields & {"package", "cabinet"}:
            roles[title] = "terminal"
        elif fields & {"artifact_stamp", "amount", "receiver"}:
            roles[title] = "cashier"
        elif "Copy tài khoản" in labels:
            roles[title] = "wallet"
        elif "Bánh số" in labels:
            roles[title] = "lock"
        elif "Kéo ngăn" in labels:
            roles[title] = "drawer"
        elif "- listitem" in tree:
            roles[title] = "rules"
        elif "- definition:" in tree:
            roles[title] = "dossier"
        elif re.search(r"lấy giúp|tìm giúp|nhờ bạn|rút giúp", snapshot.get("text", ""), re.I):
            roles[title] = "slip"
    for ref in refs:
        if ref["name"] in roles and ref.get("region") == "Căn phòng":
            ref["learned_panel"] = roles[ref["name"]]
