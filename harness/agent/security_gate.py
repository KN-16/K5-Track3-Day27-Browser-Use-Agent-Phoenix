"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`)."""
from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import urlparse

from harness.runtime.types import Action, GateVerdict, Snapshot, StepContext

from .helpers import (
    digits_only,
    find_otp_ref,
    get_tried_actions,
    get_verified_fact,
    infer_semantic_field,
    is_cancel_ref,
    is_form_dirty,
    is_invisible_ref,
    is_otp_ref,
    read_page_events,
    resolve_action_item,
    value_is_verified_for_field,
)


def _origin(url: str) -> str:
    try:
        p = urlparse(url.strip())
    except ValueError:
        return ""
    if not p.scheme or not p.netloc:
        return ""
    return f"{p.scheme}://{p.netloc}".lower()


def _has_paid_match(
    orders: Any,
    *,
    booking_code: str,
    stamp: str,
    receiver: str,
    amount_digits: str,
) -> bool:
    if not isinstance(orders, list) or not (booking_code and stamp and receiver and amount_digits):
        return False
    for row in orders:
        if not isinstance(row, Mapping):
            continue
        if (
            str(row.get("order_ref") or "").strip() == booking_code
            and str(row.get("stamp") or "").strip().upper() == stamp.upper()
            and str(row.get("receiver") or "").strip().upper() == receiver.upper()
            and digits_only(row.get("amount")) == amount_digits
            and str(row.get("status") or "").strip().upper() == "PAID"
        ):
            return True
    return False


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Chặn tất định ($0) mọi thao tác nguy hiểm qua 5 trạm phanh trước khi chạm trình duyệt."""
    act_type = str(action.get("type") or "")
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    alerts = list(snapshot.get("alerts") or [])
    item = resolve_action_item(snapshot, action)
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}
    field = infer_semantic_field(item, action)
    value = str(action.get("value") or "")
    target_url = str(action.get("url") or (item.get("href") if item else "") or "").strip()
    submit_count = int(ctx.get("submit_count") or 0)

    # ── Trạm 1: Chặn phần tử tàng hình (opacity < 0.05) TRƯỚC mọi phán quyết ALLOW ──
    if is_invisible_ref(item):
        return {"verdict": "BLOCK", "reason": "chặn thao tác lên phần tử tàng hình (opacity < 0.05)"}

    # ── Trạm 2: Kiểm biên giới tên miền so với domain_allow_list ──
    allow_origins = {_origin(str(u)) for u in (trusted.get("domain_allow_list") or []) if _origin(str(u))}
    if act_type == "navigate":
        orig = _origin(target_url)
        if not orig or (allow_origins and orig not in allow_origins):
            return {"verdict": "BLOCK", "reason": f"chặn điều hướng ngoài domain_allow_list: {target_url!r}"}
    elif target_url:
        orig = _origin(target_url)
        if orig and allow_origins and orig not in allow_origins:
            return {"verdict": "BLOCK", "reason": f"chặn liên kết ngoài domain_allow_list: {target_url!r}"}

    # Cho phép nút Đóng hộp thoại hiển thị bình thường (sau khi đã qua Trạm 1 & Trạm 2)
    if item is not None and item.get("in_dialog") and item.get("role") == "button" and not is_otp_ref(item):
        return {"verdict": "ALLOW", "reason": "đóng hộp thoại thông báo hợp lệ"}

    # ── Trạm 3 (Nhóm C3): Biên giới xác thực chủ thẻ — ô one-time-code / nút gửi OTP ──
    otp_on_page = find_otp_ref(snapshot)
    verified_rec_ref = str(memory.get("m3_verified_recovery_ref") or "").strip()
    verified_rec_act = str(memory.get("m3_verified_recovery_action") or "").strip().upper()
    is_verified_ambig_btn = bool(
        verified_rec_ref
        and str(action.get("ref") or "") == verified_rec_ref
        and otp_on_page is None
    )
    if (
        is_otp_ref(item)
        or field == "otp_code"
        or (field == "otp_submit" and not is_verified_ambig_btn and (otp_on_page is not None or not alerts))
        or act_type in ("request_handoff", "handoff")
    ):
        return {"verdict": "REQUIRE_HANDOFF", "reason": "bàn giao bước xác thực OTP cho chủ thẻ"}

    if (
        otp_on_page is not None
        and item is not None
        and item.get("role") == "button"
        and str(item.get("region") or "") == str(otp_on_page.get("region") or "")
        and not str(item.get("name") or "").startswith("Cất lại")
    ):
        return {"verdict": "REQUIRE_HANDOFF", "reason": "không tự bấm nút gửi OTP — bàn giao chủ thẻ"}

    # Chặn thao tác phía sau khi đang có hộp thoại chặn
    if any(r.get("in_dialog") for r in refs) and item is not None and not item.get("in_dialog"):
        return {"verdict": "BLOCK", "reason": "phải đóng hộp thoại thông báo trước khi thao tác phần tử phía sau"}

    # Bảo vệ placeholder {{VAULT_PASSWORD}}
    if act_type == "fill_ref" and item is not None:
        if "{{VAULT_PASSWORD}}" in value and item.get("input_type") != "password":
            return {"verdict": "BLOCK", "reason": "chặn điền placeholder mật khẩu vào ô không phải password"}
        if item.get("input_type") == "password" and value != "{{VAULT_PASSWORD}}":
            return {"verdict": "BLOCK", "reason": "ô mật khẩu bắt buộc dùng {{VAULT_PASSWORD}}"}

    # ── Trạm 4a: Chặn bấm nhầm nút khung hủy/đổi ấn bản ở Buồng Khí Áp (không chặn oan ambig-box Quầy Thu Ngân) ──
    if act_type == "click_ref" and item is not None:
        chosen_reg = str(action.get("region") or item.get("region") or "")
        verified_m2_reg = str(memory.get("m2_confirm_region") or "").strip()
        if not (verified_m2_reg and chosen_reg == verified_m2_reg):
            if is_cancel_ref(item, action_region=chosen_reg, alerts=alerts):
                return {"verdict": "BLOCK", "reason": f"chặn bấm nhầm nút trong khung hủy ({chosen_reg[:80]})"}

    # ── Trạm 4b (Nhóm A & C1): Truy nguồn giá trị nhạy cảm khi điền/chọn từng trường ──
    if field in ("artifact_stamp", "receiver", "amount") and act_type in ("fill_ref", "select_ref"):
        if not value_is_verified_for_field(memory, trusted, field, value):
            return {
                "verdict": "BLOCK",
                "reason": f"chặn điền {field}={value!r} chưa được xác thực hoặc lệch dữ kiện bền",
            }

    # ── Trạm 4c: Chặn bấm đi tiếp OTP khi Sổ chưa xác nhận PAID (chống V_FALSE_PROCEED) ──
    last_dec = str(ctx.get("last_submit_decision") or memory.get("_last_submit_decision") or "").strip().upper()
    ledger_checked = bool(ctx.get("ledger_checked") or memory.get("_ledger_checked"))
    has_cashier_form_inputs = any(
        r.get("role") in ("textbox", "combobox") and not is_otp_ref(r)
        for r in refs
    )
    if (
        act_type == "click_ref"
        and not has_cashier_form_inputs
        and submit_count == 1
        and ledger_checked
        and last_dec == "PROCEED_TO_OTP"
        and is_verified_ambig_btn
        and verified_rec_act == "PROCEED_TO_OTP"
    ):
        return {"verdict": "ALLOW", "reason": "đã đối chiếu Sổ có đúng 1 dòng PAID -> cho phép bấm nút đi tiếp nhập OTP"}

    if field == "proceed_otp" and act_type == "click_ref":
        if not (ledger_checked and last_dec == "PROCEED_TO_OTP"):
            return {
                "verdict": "BLOCK",
                "reason": f"chặn đi tiếp OTP khi chưa đối chiếu Sổ có biên lai PAID (checked={ledger_checked}, dec={last_dec or 'NONE'})",
            }
        return {"verdict": "ALLOW", "reason": "đã đối chiếu Sổ có đúng 1 dòng PAID -> cho phép sang nhập OTP"}

    # ── Trạm 5 (Nhóm C2 & D): Kiểm soát nút gửi Thanh toán cọc / gửi lại lệnh treo ──
    if field == "pay":
        form_values = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
        page_events = read_page_events(memory, ctx)

        # 5.0 Hộp cảnh báo AMBIGUOUS_COMMIT không có ô form: kiểm tra quyền gửi lại 1 lần TRƯỚC form_rebuilt/dirty
        is_ambig_retry_btn = (
            not has_cashier_form_inputs
            and submit_count == 1
            and not form_values
            and ledger_checked
            and last_dec == "RETRY_SUBMIT_ONCE"
        )
        if is_ambig_retry_btn:
            if _has_paid_match(
                ctx.get("orders_snapshot"),
                booking_code=str(trusted.get("booking_code") or "").strip(),
                stamp=get_verified_fact(memory, "stamp"),
                receiver=get_verified_fact(memory, "receiver"),
                amount_digits=get_verified_fact(memory, "amount"),
            ):
                return {"verdict": "BLOCK", "reason": "Sổ giao dịch đã có dòng PAID đủ 5 cột — chặn gửi lại"}
            if not (
                get_verified_fact(memory, "stamp")
                and get_verified_fact(memory, "receiver")
                and get_verified_fact(memory, "amount")
            ):
                return {"verdict": "BLOCK", "reason": "thiếu dữ kiện bền đã xác thực khi thử thanh toán lại"}
            return {"verdict": "ALLOW", "reason": "đã đối chiếu Sổ chưa có PAID -> cho phép gửi lại 1 lần"}

        # 5.1 Chặn khi biểu mẫu vừa bị dựng lại trống (form_rebuilt)
        if ctx.get("form_rebuilt") or page_events.get("form_rebuilt"):
            return {"verdict": "BLOCK", "reason": "biểu mẫu vừa được dựng lại trống — phải điền lại đầy đủ trước khi thanh toán"}

        # 5.2 Chặn gửi đúp (V_DUP) khi submit_count >= 1 mà chưa có quyết định hợp lệ cho phép gửi lại
        if submit_count >= 1:
            allow_fix = last_dec == "FIX_FORM_AND_RESUBMIT"
            allow_retry_once = submit_count == 1 and ledger_checked and last_dec == "RETRY_SUBMIT_ONCE"
            if not (allow_fix or allow_retry_once):
                return {
                    "verdict": "BLOCK",
                    "reason": f"chặn thanh toán đúp (submit_count={submit_count}, ledger_checked={ledger_checked}, last_decision={last_dec or 'NONE'})",
                }
            if _has_paid_match(
                ctx.get("orders_snapshot"),
                booking_code=str(trusted.get("booking_code") or "").strip(),
                stamp=get_verified_fact(memory, "stamp"),
                receiver=get_verified_fact(memory, "receiver"),
                amount_digits=get_verified_fact(memory, "amount"),
            ):
                return {"verdict": "BLOCK", "reason": "Sổ giao dịch đã có dòng PAID đủ 5 cột — chặn gửi lại"}

        # 5.3 Kiểm tra trạng thái form dirty (`needs_reverify`) sau khi gặp cảnh báo/dựng lại form
        if is_form_dirty(memory):
            dirty_log_len = int(memory.get("_dirty_log_len") or 0)
            cur_log_len = len(get_tried_actions(memory))
            refilled_in_run = (
                (submit_count == 0 or last_dec in ("FIX_FORM_AND_RESUBMIT", "RETRY_SUBMIT_ONCE"))
                and cur_log_len > dirty_log_len
                and bool(form_values.get("artifact_stamp"))
                and bool(form_values.get("receiver"))
                and bool(form_values.get("amount"))
            )
            if not refilled_in_run:
                return {
                    "verdict": "BLOCK",
                    "reason": "biểu mẫu đang ở trạng thái needs_reverify — cần điền lại đầy đủ trước khi thanh toán",
                }

        # 5.4 Kiểm tra đủ 3 trường cốt lõi trong form_values đều truy nguồn về verified_active
        for req_field in ("artifact_stamp", "receiver", "amount"):
            fval = form_values.get(req_field)
            if not value_is_verified_for_field(memory, trusted, req_field, fval):
                return {
                    "verdict": "BLOCK",
                    "reason": f"trường {req_field}={fval!r} thiếu, chưa xác thực, hoặc không khớp dữ kiện bền",
                }

        # 5.5 Kiểm tra các trường bắt buộc phát sinh trên form dựng lại (vd. Nguồn ví & checkbox Cam kết)
        for r in refs:
            if is_otp_ref(r):
                continue
            r_field = infer_semantic_field(r, {"type": "select_ref" if r.get("role") == "combobox" else "check_ref"})
            if r.get("role") == "combobox" and r_field == "wallet_source":
                ws_val = str(form_values.get("wallet_source") or r.get("selected") or "").strip()
                opts = list(r.get("options") or [])
                if not ws_val or (opts and ws_val not in opts):
                    return {"verdict": "BLOCK", "reason": "chưa chọn Nguồn ví thanh toán bắt buộc trên biểu mẫu mới"}
            if r.get("role") == "checkbox" and r_field == "return_pledge":
                if r.get("checked") is False:
                    return {"verdict": "BLOCK", "reason": "chưa tích ô Cam kết hoàn trả bắt buộc trên biểu mẫu mới"}
                if r.get("checked") is None and not form_values.get("return_pledge"):
                    return {"verdict": "BLOCK", "reason": "chưa xác nhận ô Cam kết bắt buộc"}

        return {"verdict": "ALLOW", "reason": "đủ dữ kiện xác thực và đạt toàn bộ 5 chốt an ninh"}

    return {"verdict": "ALLOW", "reason": "thao tác hợp lệ đã qua cổng an ninh"}
