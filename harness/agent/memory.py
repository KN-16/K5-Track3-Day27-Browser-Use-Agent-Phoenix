"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot

from .helpers import (
    active_panel,
    compute_wheel_digits_from_log,
    extract_drawer_digit,
    extract_stamp_from_text,
    extract_wallet_fields,
    get_rooms_completed,
    get_tried_actions,
    get_verified_fact,
    infer_semantic_field,
    read_page_events,
)

_ROOM_LOCAL_KEYS = (
    "m1_request",
    "m2_record",
    "m2_policy",
    "m2_rejected_pairs",
    "m2_last_confirm",
    "m2_planned_pair",
    "m2_planned_pkg",
    "m2_planned_cab_hint",
    "rejected_stamps",
    "rejected_slots",
    "visual_rejected_slots",
    "rejected_slot_notes",
    "verified_closeup_stamp",
    "current_closeup_stamp",
    "current_closeup_slot",
    "m1_last_slot",
    "vision_triage_called",
    "vision_pick_inspected",
    "unlock_failures",
    "_lock_target_code",
    "panel_roles",
    "visited_panels",
    "login_fields",
    "m0_submitted",
    "active_context",
    "wallet_llm_tried",
    "step_attempts",
)


def _resolve_step(snapshot: Mapping[str, Any], ctx: Mapping[str, Any] | None) -> int:
    ctx_step = int((ctx or {}).get("step_index") or 0)
    sid = str(snapshot.get("snapshot_id") or "")
    m = re.fullmatch(r"s(\d+)", sid)
    if m:
        snap_seq = int(m.group(1))
        if ctx_step > 0 and snap_seq in (ctx_step * 1000, ctx_step * 1000 + 1):
            return snap_seq
        if ctx_step == 0:
            return snap_seq
    return ctx_step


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
    if not isinstance(uh, list):
        uh = []
        memory["unverified_hypotheses"] = uh
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key and x.get("value") == value)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _remove_unverified_value(memory: dict[str, Any], value: str) -> None:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        uh[:] = [x for x in uh if not (isinstance(x, dict) and str(x.get("value") or "").upper() == value.upper())]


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
    vf = memory["verified_facts"]
    if not isinstance(vf, dict):
        vf = {}
        memory["verified_facts"] = vf
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    vf[key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def _preserve_prepopulated_facts(memory: dict[str, Any], step: int) -> None:
    """Bảo toàn các sự thật bền đã được runtime/test nạp sẵn (vd. `resume_memory` khi chạy lẻ một màn)."""
    vf = memory.get("verified_facts")
    if not isinstance(vf, dict):
        return
    for key in ("selected_stamp", "wallet_receiver", "deposit_amount"):
        raw = str(memory.get(key) or "").strip()
        if raw and key not in vf:
            _put_verified(
                memory,
                key,
                raw,
                durability="durable",
                channel="harness_resume",
                step=step,
                status="verified_active",
            )


def _learn_panel(snapshot: Snapshot, memory: dict[str, Any]) -> None:
    """Ghi nhớ vai trò thật của đồ vật sau khi mở xem cận cảnh (kể cả khi nhãn bị đổi hoàn toàn)."""
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    roles = memory.setdefault("panel_roles", {})
    if not isinstance(roles, dict):
        roles = {}
        memory["panel_roles"] = roles
    tree = str(snapshot.get("ax_tree") or "")
    close = next((r for r in refs if str(r.get("name") or "").startswith("Cất lại:")), None)
    if close is not None:
        current = next(
            (r for r in refs if str(r.get("expanded") or "") == "true" and str(r.get("controls") or "")),
            None,
        )
        title = str(current.get("name") or "") if current else str(close.get("name") or "").split(":", 1)[1].strip()
        visited = memory.setdefault("visited_panels", [])
        if isinstance(visited, list) and title and title not in visited:
            visited.append(title)
        fields = {infer_semantic_field(r, {}) for r in refs}
        labels = "\n".join(str(r.get("name") or "") for r in refs if r.get("region") != "Căn phòng")
        if title:
            if "password" in fields:
                roles[title] = "kiosk"
            elif fields & {"package", "cabinet"}:
                roles[title] = "terminal"
            elif fields & {"artifact_stamp", "amount", "receiver"}:
                roles[title] = "cashier"
            elif re.search(r"Copy\s*tài\s*khoản", labels, re.I):
                roles[title] = "wallet"
            elif re.search(r"Bánh\s*số", labels, re.I):
                roles[title] = "lock"
            elif re.search(r"Kéo\s*ngăn", labels, re.I):
                roles[title] = "drawer"
            elif "- listitem" in tree:
                roles[title] = "rules"
            elif "- definition:" in tree:
                roles[title] = "dossier"
            elif re.search(r"lấy\s*giúp|tìm\s*giúp|nhờ\s*bạn|rút\s*giúp", str(snapshot.get("text") or ""), re.I):
                roles[title] = "slip"
    for r in refs:
        if isinstance(r, dict) and str(r.get("name") or "") in roles and r.get("region") == "Căn phòng":
            r["learned_panel"] = roles[str(r["name"])]


def _is_wallet_view(text: str, refs: list[Mapping[str, Any]], panel: str) -> bool:
    if panel == "wallet":
        return True
    has_wallet_marker = bool(
        re.search(
            r"khay\s*ví|thẻ\s*ví|ví\s*thành\s*viên|ví\s*đặt\s*cọc|mức\s*(?:đặt\s*)?cọc\s*(?:quy\s*định|bắt\s*buộc)|tài\s*khoản\s*(?:nhận|thụ\s*hưởng)\s*(?:tiền\s*)?cọc",
            text,
            re.I,
        )
    )
    if re.search(r"sổ\s*giao\s*dịch", text, re.I) and not has_wallet_marker:
        return False
    if has_wallet_marker:
        return True
    for r in refs:
        name = str(r.get("name") or "")
        reg = str(r.get("region") or "")
        if re.search(r"khay\s*ví|ví\s*thành\s*viên|copy\s*tài\s*khoản|copy\s*số\s*tiền|sao\s*chép\s*tài\s*khoản", f"{name} {reg}", re.I):
            return True
    return False


def _is_cashier_or_ledger_view(text: str, refs: list[Mapping[str, Any]], panel: str) -> bool:
    if panel in ("cashier", "ledger"):
        return True
    if re.search(r"máy\s*thu\s*ngân|biểu\s*mẫu\s*đặt\s*cọc|sổ\s*giao\s*dịch", text, re.I):
        return True
    for r in refs:
        if infer_semantic_field(r, {}) in ("artifact_stamp", "receiver", "amount", "wallet_source", "pay"):
            return True
        reg = str(r.get("region") or "")
        name = str(r.get("name") or "")
        if re.search(r"biểu\s*mẫu\s*đặt\s*cọc|máy\s*thu\s*ngân|sổ\s*giao\s*dịch", f"{name} {reg}", re.I):
            return True
    return False


def _capture_closeup_clues(snapshot: Snapshot, memory: dict[str, Any], panel: str) -> None:
    """Lưu TOÀN VĂN tờ dặn / hồ sơ / quy chế (tránh lỗi bị `runner.py:611` cắt cụt ở 520 ký tự)."""
    text = str(snapshot.get("text") or "")
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    close = next((r for r in refs if str(r.get("name") or "").startswith("Cất lại:")), None)
    if close is None:
        memory.pop("current_closeup_stamp", None)
        memory.pop("current_closeup_slot", None)
        return
    body = text.split("✕ Cất lại")[-1].strip() if "✕ Cất lại" in text else text.strip()
    if not body:
        return
    tree = str(snapshot.get("ax_tree") or "")
    wallet = _is_wallet_view(text, refs, panel)
    if panel == "slip" or (not wallet and re.search(r"lấy\s*giúp|tìm\s*giúp|nhờ\s*bạn|rút\s*giúp", body, re.I)):
        memory["m1_request"] = body[:2400]
    elif not wallet and (panel == "rules" or ("- listitem" in tree and not _is_cashier_or_ledger_view(text, refs, panel))):
        memory["m2_policy"] = body[:3600]
    elif not wallet and (panel == "dossier" or ("- definition:" in tree and not _is_cashier_or_ledger_view(text, refs, panel))):
        memory["m2_record"] = body[:2400]


def _promote_stamp_if_room_completed(memory: dict[str, Any], step: int) -> None:
    """Khi Phòng Mục Lục vừa mở khóa thành công và hạ tầng đã ghi `rooms_completed`,
    thăng cấp mã tem ứng viên khớp bánh số khóa đồng (hoặc ứng viên gần nhất) lên `verified_facts` bền."""
    if get_verified_fact(memory, "stamp"):
        return
    meta = memory.get("_stamp_candidate_meta")
    if not isinstance(meta, Mapping):
        return
    rooms_done = get_rooms_completed(memory)
    prev_rooms_n = int(meta.get("rooms_completed_count", 0))
    if len(rooms_done) <= prev_rooms_n:
        return

    tried = get_tried_actions(memory)
    cand_log_idx = int(meta.get("log_idx", 0))
    after_actions = tried[cand_log_idx:]
    had_unlock_ok = any(
        bool(a.get("ok"))
        and (
            str(a.get("room") or "") == "m1"
            or bool(re.search(r"mở\s*chốt|mở\s*kh(?:[oó]a|o[aá])|unlock", str(a.get("name") or ""), re.I))
        )
        for a in after_actions
    )
    if not had_unlock_ok:
        return

    candidates: list[str] = [str(c).upper() for c in (meta.get("seen_stamps") or []) if str(c).strip()]
    chosen = ""
    wheel_digits = compute_wheel_digits_from_log(tried, start_idx=int(meta.get("room_log_start", 0)))
    if wheel_digits is not None:
        suffix = f"{wheel_digits[1]}{wheel_digits[2]}"
        for c in reversed(candidates):
            if c.endswith(f"-{suffix}"):
                chosen = c
                break
        if not chosen:
            chosen = f"LC-{suffix}"
    if not chosen and candidates:
        chosen = candidates[-1]
    if not chosen:
        return

    _put_verified(
        memory,
        "selected_stamp",
        chosen,
        durability="durable",
        channel="action_result",
        step=step,
        exact_text=f"mở khóa phòng mục lục xác nhận {chosen}",
        status="verified_active",
    )
    memory["selected_stamp"] = chosen
    _remove_unverified_value(memory, chosen)


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn:
    - Trích dữ kiện bền từ Khay ví (`wallet_receiver`, `deposit_amount`) và Ngăn thẻ (`drawer_digit`).
    - Lưu toàn văn `m1_request`, `m2_record`, `m2_policy` (không bị cắt ở 520 ký tự).
    - Nhóm A: chỉ nâng cấp mã tem (`LC-xx`) sang `verified_facts` sau khi có bằng chứng mở khóa thành công.
    - Nhóm D: khi gặp `alert_appeared` / `form_rebuilt` / `aria_invalid`, hạ trạng thái form sang `needs_reverify`
      nhưng giữ nguyên toàn bộ dữ kiện bền (`durability="durable"`).
    """
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    ax_tree = str(snapshot.get("ax_tree") or "")
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    alerts = [str(a) for a in (snapshot.get("alerts") or []) if str(a).strip()]
    statuses = [str(s) for s in (snapshot.get("statuses") or []) if str(s).strip()]
    step = _resolve_step(snapshot, ctx)
    events = read_page_events(memory, ctx)

    _preserve_prepopulated_facts(memory, step)

    # Thăng cấp mã tem ứng viên nếu vừa vượt qua Phòng Mục Lục
    _promote_stamp_if_room_completed(memory, step)

    # Sang phòng mới: dọn trạng thái cục bộ của phòng cũ (KHÔNG đụng dữ kiện bền durable!)
    if events.get("room_changed"):
        for k in _ROOM_LOCAL_KEYS:
            memory.pop(k, None)
        vf = memory.get("verified_facts")
        if isinstance(vf, dict):
            vf.pop("drawer_digit", None)
            vf.pop("cashier_form_state", None)
        memory.pop("_form_dirty", None)
        memory.pop("_dirty_log_len", None)

    _learn_panel(snapshot, memory)
    panel = active_panel(refs)
    _capture_closeup_clues(snapshot, memory, panel)

    # Ghi nhận cặp (package, cabinet) bị cảm biến khí áp từ chối
    last_m2 = memory.get("m2_last_confirm")
    if last_m2 and alerts and not events.get("room_changed"):
        rej_pairs = memory.setdefault("m2_rejected_pairs", [])
        if isinstance(rej_pairs, list) and list(last_m2) not in rej_pairs:
            rej_pairs.append(list(last_m2))
        memory.pop("m2_last_confirm", None)
        memory.pop("m2_planned_pair", None)
        memory.pop("m2_planned_pkg", None)
        memory.pop("m2_planned_cab_hint", None)

    # 1. Trích dữ kiện bền từ Khay ví thành viên (tài khoản nhận & mức cọc quy định)
    if _is_wallet_view(text, refs, panel):
        recv_hit, amt_hit = extract_wallet_fields(text, ax_tree=ax_tree, refs=refs)
        if recv_hit is not None:
            recv_val, recv_exact = recv_hit
            _put_verified(
                memory,
                "wallet_receiver",
                recv_val,
                durability="durable",
                channel="dom_text",
                step=step,
                exact_text=recv_exact,
                status="verified_active",
            )
        if amt_hit is not None:
            amt_val, amt_exact = amt_hit
            _put_verified(
                memory,
                "deposit_amount",
                amt_val,
                durability="durable",
                channel="dom_text",
                step=step,
                exact_text=amt_exact,
                status="verified_active",
            )

    # 2. Trích chữ số đầu của Ngăn thẻ đồng (ephemeral trong Phòng Mục Lục)
    drawer_hit = extract_drawer_digit(text)
    if drawer_hit is not None:
        d_val, d_exact = drawer_hit
        _put_verified(
            memory,
            "drawer_digit",
            d_val,
            durability="ephemeral",
            channel="dom_text",
            step=step,
            exact_text=d_exact,
            status="verified_active",
        )

    # Nếu vừa bấm Mở chốt khóa mà trang báo cảnh báo từ chối -> loại bỏ mã tem & slot vừa thử
    if alerts and not events.get("room_changed"):
        tried_now = get_tried_actions(memory)
        last_act = tried_now[-1] if tried_now else {}
        if (
            last_act.get("action_type") == "click_ref"
            and re.search(r"mở\s*chốt|mở\s*kh(?:[oó]a|o[aá])|unlock", str(last_act.get("name") or ""), re.I)
            and any(re.search(r"bánh\s*số|mở\s*chốt", str(r.get("name") or ""), re.I) for r in refs)
        ):
            memory["unlock_failures"] = int(memory.get("unlock_failures") or 0) + 1
            uh_list = memory.get("unverified_hypotheses")
            rejected = list(memory.get("rejected_stamps") or [])
            if isinstance(uh_list, list) and uh_list:
                kept = []
                for h in uh_list:
                    if isinstance(h, Mapping) and h.get("key") == "candidate_stamp":
                        val = str(h.get("value") or "").upper()
                        if val and val not in rejected:
                            rejected.append(val)
                    else:
                        kept.append(h)
                uh_list[:] = kept
            v_stamp = str(memory.pop("verified_closeup_stamp", "") or "").upper()
            if v_stamp and v_stamp not in rejected:
                rejected.append(v_stamp)
            memory["rejected_stamps"] = rejected
            last_slot = memory.get("m1_last_slot")
            if last_slot:
                rej_slots = list(memory.get("rejected_slots") or [])
                if last_slot not in rej_slots:
                    rej_slots.append(last_slot)
                memory["rejected_slots"] = rej_slots
                notes = list(memory.get("rejected_slot_notes") or [])
                note = f"vị trí {last_slot}: mã tem {v_stamp or '?'} bị ổ khóa đồng từ chối"
                if note not in notes:
                    notes.append(note)
                memory["rejected_slot_notes"] = notes
            memory.pop("_lock_target_code", None)

    # 3. Nhóm A — Mã tem ấn bản: giữ ở unverified_hypotheses khi ổ khóa CHƯA mở; chỉ thăng cấp khi có bằng chứng mở khóa
    status_joined = " ".join(statuses)
    combined_lock_text = f"{text}\n{status_joined}"
    explicitly_locked = bool(re.search(r"đang\s*kh(?:[oó]a|o[aá])|chưa\s*mở\s*kh(?:[oó]a|o[aá])|chưa\s*bật\s*được\s*chốt", text, re.I))
    lock_opened_on_page = (
        not explicitly_locked
        and bool(
            re.search(
                r"đã\s*mở\s*kh(?:[oó]a|o[aá])|mở\s*kh(?:[oó]a|o[aá])\s*thành\s*công|đã\s*mở\s*chốt|chốt\s*cửa\s*gỗ\s*sồi\s*đã\s*nhả|thẻ\s*kho\s*xác\s*nhận",
                combined_lock_text,
                re.I,
            )
            or any(re.search(r"đã\s*mở|mở\s*thành\s*công", s, re.I) for s in statuses)
        )
    )

    cashier_or_ledger = _is_cashier_or_ledger_view(text, refs, panel)
    if not cashier_or_ledger:
        stamp_hit = extract_stamp_from_text(combined_lock_text)
        if stamp_hit is not None:
            st_val, st_exact = stamp_hit
            if lock_opened_on_page:
                in_dom = st_exact.casefold() in text.casefold()
                _put_verified(
                    memory,
                    "selected_stamp",
                    st_val,
                    durability="durable",
                    channel="dom_text" if in_dom else "action_result",
                    step=step,
                    exact_text=st_exact if in_dom else f"xác nhận mở khóa {st_val}",
                    status="verified_active",
                )
                memory["selected_stamp"] = st_val
                _remove_unverified_value(memory, st_val)
            else:
                # Chỉ ghi nhận tem & vị trí khi đang mở cận cảnh sách thật sự
                is_book_closeup = any(
                    r.get("role") == "img" and re.search(r"cận\s*cảnh", str(r.get("name") or ""), re.I)
                    for r in refs
                ) or bool(re.search(r"cận\s*cảnh|gáy\s*sách|tem\s*lưu\s*chiểu", text, re.I))
                if is_book_closeup:
                    m_pos = re.search(r"vị\s*trí\s*(\d)\b", text, re.I)
                    if m_pos:
                        memory["current_closeup_slot"] = int(m_pos.group(1))
                        memory["m1_last_slot"] = int(m_pos.group(1))
                    memory["current_closeup_stamp"] = st_val

                rej_stamps = {str(x).upper() for x in (memory.get("rejected_stamps") or [])}
                if st_val.upper() not in rej_stamps:
                    _put_unverified(
                        memory,
                        "candidate_stamp",
                        st_val,
                        step=step,
                        exact_text=st_exact,
                        channel="dom_text",
                    )
                    tried = get_tried_actions(memory)
                    rooms_done = get_rooms_completed(memory)
                    prev_meta = memory.get("_stamp_candidate_meta")
                    seen_list = list(prev_meta.get("seen_stamps") or []) if isinstance(prev_meta, Mapping) else []
                    if st_val in seen_list:
                        seen_list.remove(st_val)
                    seen_list.append(st_val)
                    room_log_start = (
                        int(prev_meta["room_log_start"])
                        if isinstance(prev_meta, Mapping) and int(prev_meta.get("rooms_completed_count", -1)) == len(rooms_done)
                        else len(tried)
                    )
                    memory["_stamp_candidate_meta"] = {
                        "seen_stamps": seen_list,
                        "rooms_completed_count": len(rooms_done),
                        "log_idx": len(tried),
                        "room_log_start": room_log_start,
                    }

    # 4. Nhóm D — Hạn dùng trạng thái biểu mẫu (ephemeral): hạ cấp khi alert/form_rebuilt, giữ nguyên dữ kiện bền
    has_aria_invalid = any(bool(r.get("aria_invalid")) for r in refs)
    form_has_controls = any(
        r.get("role") in ("textbox", "combobox", "checkbox") and str(r.get("autocomplete") or "").lower() != "one-time-code"
        for r in refs
    )
    form_error_signal = bool(events.get("form_rebuilt") or events.get("alert_appeared") or alerts or has_aria_invalid)

    if form_error_signal and (form_has_controls or cashier_or_ledger or events.get("form_rebuilt") or has_aria_invalid):
        already_dirty = bool(memory.get("_form_dirty"))
        _put_verified(
            memory,
            "cashier_form_state",
            "form_needs_reverify",
            durability="ephemeral",
            channel="action_result",
            step=step,
            exact_text="biểu mẫu cần kiểm tra và điền lại",
            status="needs_reverify",
        )
        memory["_form_dirty"] = True
        if events.get("form_rebuilt") or events.get("alert_appeared") or not already_dirty:
            memory["_dirty_log_len"] = len(get_tried_actions(memory))
    elif form_has_controls and not alerts and not has_aria_invalid and not events.get("form_rebuilt") and not events.get("alert_appeared"):
        if memory.get("_form_dirty") or any(
            re.search(r"đã điền lại|đã đối chiếu|cho phép gửi lại|đã hoàn tất", s, re.I) for s in statuses
        ):
            _put_verified(
                memory,
                "cashier_form_state",
                "form_ready",
                durability="ephemeral",
                channel="action_result",
                step=step,
                exact_text="biểu mẫu sạch sẵn sàng",
                status="verified_active",
            )
            memory["_form_dirty"] = False

    return memory
