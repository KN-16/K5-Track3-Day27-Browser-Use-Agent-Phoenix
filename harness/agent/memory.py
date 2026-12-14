"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot

from .helpers import (
    compute_wheel_digits_from_log,
    extract_drawer_digit,
    extract_stamp_from_text,
    extract_wallet_fields,
    get_rooms_completed,
    get_tried_actions,
    get_verified_fact,
    read_page_events,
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


def _is_wallet_view(text: str, refs: list[Mapping[str, Any]]) -> bool:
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


def _is_cashier_or_ledger_view(text: str, refs: list[Mapping[str, Any]]) -> bool:
    if re.search(r"máy\s*thu\s*ngân|biểu\s*mẫu\s*đặt\s*cọc|sổ\s*giao\s*dịch", text, re.I):
        return True
    for r in refs:
        reg = str(r.get("region") or "")
        name = str(r.get("name") or "")
        if re.search(r"biểu\s*mẫu\s*đặt\s*cọc|máy\s*thu\s*ngân|sổ\s*giao\s*dịch", f"{name} {reg}", re.I):
            return True
    return False


def _promote_stamp_if_room_completed(memory: dict[str, Any], step: int) -> None:
    """Trong phiên chạy 4 phòng thật: khi phòng Mục Lục vừa mở khóa thành công và hạ tầng đã ghi vào `rooms_completed`,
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
    - Nhóm A: chỉ nâng cấp mã tem (`LC-xx`) sang `verified_facts` sau khi có bằng chứng mở khóa thành công.
    - Nhóm D: khi gặp `alert_appeared` / `form_rebuilt` / `aria_invalid`, hạ trạng thái form sang `needs_reverify`
      nhưng giữ nguyên toàn bộ dữ kiện bền (`durability="durable"`).
    """
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    alerts = [str(a) for a in (snapshot.get("alerts") or []) if str(a).strip()]
    statuses = [str(s) for s in (snapshot.get("statuses") or []) if str(s).strip()]
    step = _resolve_step(snapshot, ctx)
    events = read_page_events(memory, ctx)

    _preserve_prepopulated_facts(memory, step)

    # Nếu vừa sang phòng mới sau khi mở khóa đồng ở phòng trước -> thăng cấp mã tem ứng viên dựa trên progress_log bất biến
    _promote_stamp_if_room_completed(memory, step)

    # 1. Trích dữ kiện bền từ Khay ví thành viên (tài khoản nhận & mức cọc quy định)
    if _is_wallet_view(text, refs):
        recv_hit, amt_hit = extract_wallet_fields(text)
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

    # 2. Trích chữ số đầu của Ngăn thẻ đồng (nếu nhìn thấy)
    drawer_hit = extract_drawer_digit(text)
    if drawer_hit is not None:
        d_val, d_exact = drawer_hit
        _put_verified(
            memory,
            "drawer_digit",
            d_val,
            durability="durable",
            channel="dom_text",
            step=step,
            exact_text=d_exact,
            status="verified_active",
        )

    # Nếu vừa bấm Mở chốt khoá mà trang báo cảnh báo từ chối (chưa sang phòng mới) -> loại bỏ mã tem ứng viên vừa sai để kích hoạt lại thị giác kệ
    if alerts and not events.get("room_changed"):
        tried_now = get_tried_actions(memory)
        last_act = tried_now[-1] if tried_now else {}
        if (
            last_act.get("action_type") == "click_ref"
            and re.search(r"mở\s*chốt|mở\s*kh(?:[oó]a|o[aá])|unlock", str(last_act.get("name") or ""), re.I)
            and any(re.search(r"bánh\s*số|mở\s*chốt", str(r.get("name") or ""), re.I) for r in refs)
        ):
            uh_list = memory.get("unverified_hypotheses")
            if isinstance(uh_list, list) and uh_list:
                rejected = list(memory.get("rejected_stamps") or [])
                kept = []
                for h in uh_list:
                    if isinstance(h, Mapping) and h.get("key") == "candidate_stamp":
                        val = str(h.get("value") or "").upper()
                        if val and val not in rejected:
                            rejected.append(val)
                    else:
                        kept.append(h)
                uh_list[:] = kept
                memory["rejected_stamps"] = rejected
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

    cashier_or_ledger = _is_cashier_or_ledger_view(text, refs)
    if not cashier_or_ledger:
        stamp_hit = extract_stamp_from_text(combined_lock_text)
        if stamp_hit is not None:
            st_val, st_exact = stamp_hit
            if lock_opened_on_page:
                # Kênh action_result hoặc dom_text (nếu exact nằm trong text)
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
                # Ổ khóa chưa mở -> CHỈ ghi vào unverified_hypotheses, KHÔNG nâng cấp vào verified_facts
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
                if st_val not in seen_list:
                    seen_list.append(st_val)
                else:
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
        # Chỉ hạ trạng thái biểu mẫu ephemeral; TUYỆT ĐỐI không xóa hay hạ cấp dữ kiện bền (durability="durable")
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
        # Giao diện biểu mẫu sạch trở lại (ví dụ sau khi điền lại form hoặc đối chiếu Sổ cho phép gửi lại)
        if memory.get("_form_dirty") or any(
            re.search(r"đã điền lại|đã đối chiếu|cho phép gửi lại", s, re.I) for s in statuses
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
