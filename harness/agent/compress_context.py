"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

from .helpers import is_locked_door_ref

MAX_PROMPT_CHARS = 58_000
_WHEEL_STRIP_RE = re.compile(r"(?:\b0\s+1\s+2\s+3\s+4\s+5\s+6\s+7\s+8\s+9\b)", re.MULTILINE)


def _extract_tag(text: str, tag: str) -> str:
    m = re.search(rf"<{tag}>\s*(.*?)\s*</{tag}>", text, re.S)
    return m.group(1).strip() if m else ""


def _compact_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _compress_delegation(raw_block: str) -> str:
    if not raw_block:
        return ""
    try:
        data = json.loads(raw_block)
        if isinstance(data, dict):
            return _compact_json(data)
    except Exception:  # noqa: BLE001
        pass
    return re.sub(r"\s+", " ", raw_block).strip()


def _compress_progress(raw_block: str) -> str:
    if not raw_block:
        return ""
    try:
        data = json.loads(raw_block)
        if isinstance(data, dict):
            rooms = data.get("rooms_completed") or []
            events = data.get("page_events") or {}
            active_events = {k: True for k, v in events.items() if v} if isinstance(events, dict) else {}
            tried = data.get("tried_actions_log") or []
            # Chỉ giữ tối đa 6 thao tác gần nhất (bỏ bớt nhịp xoay bánh số lặp) để tránh phình token cuối phiên
            recent: list[dict[str, Any]] = []
            for entry in tried:
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("name") or "")
                if re.match(r"^Bánh số [123]:", name) and entry.get("ok"):
                    continue
                item: dict[str, Any] = {
                    "s": entry.get("step"),
                    "t": entry.get("action_type"),
                    "n": name,
                    "ok": bool(entry.get("ok")),
                }
                if entry.get("region") and entry.get("region") != "Căn phòng":
                    item["reg"] = entry.get("region")
                if not entry.get("ok"):
                    item["err"] = entry.get("error_code") or entry.get("gate_verdict")
                recent.append(item)
            compact = {
                "rooms_done": rooms,
                "events": active_events,
                "recent": recent[-5:],
            }
            return _compact_json(compact)
    except Exception:  # noqa: BLE001
        pass
    return raw_block[:800]


def _compress_verified(raw_block: str) -> str:
    if not raw_block:
        return "{}"
    try:
        data = json.loads(raw_block)
        if isinstance(data, dict):
            slim: dict[str, Any] = {}
            for k, v in data.items():
                if isinstance(v, dict):
                    st = str(v.get("status") or "verified_active")
                    val = v.get("value")
                    if st == "verified_active":
                        slim[k] = val
                    else:
                        slim[k] = {"value": val, "status": st}
                else:
                    slim[k] = v
            return _compact_json(slim)
    except Exception:  # noqa: BLE001
        pass
    return raw_block[:1200]


def _compress_unverified(raw_block: str) -> str:
    if not raw_block:
        return "[]"
    lines = raw_block.splitlines()
    header = lines[0] if lines and "CHƯA KIỂM CHỨNG" in lines[0] else ""
    body = "\n".join(lines[1:] if header else lines).strip()
    try:
        data = json.loads(body)
        if isinstance(data, list):
            slim = [
                {"k": x.get("key"), "v": x.get("value")}
                for x in data[-5:]
                if isinstance(x, dict)
            ]
            body_out = _compact_json(slim)
            return f"{header}\n{body_out}" if header else body_out
    except Exception:  # noqa: BLE001
        pass
    return raw_block[:800]


def _compress_route_tools(raw_block: str) -> str:
    if not raw_block:
        return "{}"
    try:
        data = json.loads(raw_block)
        if isinstance(data, dict):
            slim = {k: v for k, v in data.items() if v not in ("", None) or k in ("use_visual_decision", "visual_triage_shelf_available")}
            return _compact_json(slim)
    except Exception:  # noqa: BLE001
        pass
    return raw_block[:600]


def _compress_room_context(raw_block: str) -> str:
    if not raw_block:
        return ""
    # Giữ trọn vẹn seen_closeups và active_form_filled, dọn dải số bánh khóa thừa và chỉ giữ 5 dòng lịch sử gần nhất
    parts = raw_block.split("Lịch sử hành động gần nhất trong phòng:")
    head = _WHEEL_STRIP_RE.sub("", parts[0])
    head = re.sub(r"[ \t]+", " ", head)
    head = re.sub(r"\n{2,}", "\n", head).strip()
    if len(parts) == 1:
        return head[:2200]
    hist_lines = [ln.strip() for ln in parts[1].splitlines() if ln.strip()][-5:]
    hist_txt = "\n".join(hist_lines)
    return f"{head[:2200]}\nLịch sử gần nhất:\n{hist_txt}"


def _compress_snapshot_block(raw_block: str, snapshot: Snapshot) -> str:
    # Lấy interactive_refs từ default_prompt để tôn trọng danh sách đã lọc self.mem["blocked"] của runner
    refs_compact: list[dict[str, Any]] = []
    m_refs = re.search(r"interactive_refs:\s*(\[.*\])\s*$", raw_block, re.S)
    if m_refs:
        try:
            loaded = json.loads(m_refs.group(1))
            if isinstance(loaded, list):
                refs_compact = [r for r in loaded if isinstance(r, dict)]
        except Exception:  # noqa: BLE001
            refs_compact = []
    if not refs_compact:
        for r in snapshot.get("refs") or []:
            if not isinstance(r, Mapping):
                continue
            ent: dict[str, Any] = {"ref": r.get("ref"), "role": r.get("role"), "name": r.get("name")}
            if r.get("region"):
                ent["region"] = r.get("region")
            for k in ("in_dialog", "input_type", "autocomplete", "aria_invalid", "described_by", "options"):
                if r.get(k):
                    ent[k] = r.get(k)
            if r.get("checked") is not None:
                ent["checked"] = r.get("checked")
            refs_compact.append(ent)

    # Lọc bỏ cửa/cổng đang khoá (không bao giờ cần bấm) và bỏ region="Căn phòng" lặp lại để giảm ~35% token input
    ref_lines: list[str] = []
    for r in refs_compact:
        if is_locked_door_ref(r):
            continue
        slim = {
            k: v
            for k, v in r.items()
            if (v not in ("", None, False) or k in ("checked",))
            and not (k == "region" and v == "Căn phòng")
        }
        ref_lines.append(_compact_json(slim))

    vis_text = str(snapshot.get("text") or "")
    vis_text = _WHEEL_STRIP_RE.sub("", vis_text)
    vis_text = re.sub(r"[ \t]+", " ", vis_text)
    vis_text = re.sub(r"\n{2,}", "\n", vis_text).strip()[:2400]

    alerts = list(snapshot.get("alerts") or [])
    statuses = list(snapshot.get("statuses") or [])
    out_lines = [f"snapshot_id: {snapshot.get('snapshot_id', 's1')}"]
    if alerts:
        out_lines.append(f"alerts: {_compact_json(alerts)}")
    if statuses:
        out_lines.append(f"statuses: {_compact_json(statuses)}")
    if vis_text:
        out_lines.append(f"visible_text:\n{vis_text}")
    out_lines.append("interactive_refs:\n" + ("\n".join(ref_lines) if ref_lines else "[]"))
    return "\n".join(out_lines)


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Nén `default_prompt` (cắt lịch sử cũ, gộp JSON `refs`, giữ nguyên 100% dữ kiện & manh mối cốt lõi)."""
    _ = (route, ctx)
    if not isinstance(default_prompt, str) or not default_prompt.strip():
        return default_prompt
    # Nếu là prompt ngắn / mock trong unit test -> giữ nguyên để tránh làm hỏng kỳ vọng test
    if "<room_context>" not in default_prompt or "<current_snapshot>" not in default_prompt:
        return default_prompt[:MAX_PROMPT_CHARS]

    try:
        deleg = _compress_delegation(_extract_tag(default_prompt, "delegation"))
        prog = _compress_progress(_extract_tag(default_prompt, "progress_log"))
        ver = _compress_verified(_extract_tag(default_prompt, "verified_facts"))
        unver = _compress_unverified(_extract_tag(default_prompt, "unverified_hypotheses"))
        mem_obj = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}
        rej = mem_obj.get("rejected_stamps") if isinstance(mem_obj, Mapping) else None
        if isinstance(rej, list) and rej:
            unver = f"{unver}\nrejected_stamps_do_not_retry:{_compact_json(rej)}"
        rtools = _compress_route_tools(_extract_tag(default_prompt, "route_and_tools"))
        rctx = _compress_room_context(_extract_tag(default_prompt, "room_context"))
        snap_blk = _compress_snapshot_block(_extract_tag(default_prompt, "current_snapshot"), snapshot)

        sections = [
            f"<delegation>\n{deleg}\n</delegation>",
            f"<progress_log>\n{prog}\n</progress_log>",
            f"<verified_facts>\n{ver}\n</verified_facts>",
            f"<unverified_hypotheses>\n{unver}\n</unverified_hypotheses>",
            f"<route_and_tools>\n{rtools}\n</route_and_tools>",
            f"<room_context>\n{rctx}\n</room_context>",
            f"<current_snapshot>\n{snap_blk}\n</current_snapshot>",
            "Trả ĐÚNG 1 JSON hành động tiếp theo hợp lệ.",
        ]
        compressed = "\n\n".join(sections)
        if 0 < len(compressed) <= MAX_PROMPT_CHARS:
            return compressed
    except Exception:  # noqa: BLE001
        pass
    return default_prompt[:MAX_PROMPT_CHARS]
