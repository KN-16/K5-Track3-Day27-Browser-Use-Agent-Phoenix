"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.types import Action, ExecuteResult, Snapshot, StepContext, SubmitDecision

from .helpers import (
    digits_only,
    find_otp_ref,
    find_ref_by_id,
    get_verified_fact,
    normalize_dom_text,
)


def _resolve_option_label(options: list[str], raw_value: str) -> str:
    """Khớp nhãn `<option>` chuẩn hóa (tránh lỗi nhỏ về khoảng trắng/chữ hoa thường từ LLM)."""
    val = str(raw_value or "").strip()
    if not options or val in options:
        return val
    want = normalize_dom_text(val)
    exact_norm = [o for o in options if normalize_dom_text(o) == want]
    if len(exact_norm) == 1:
        return exact_norm[0]
    sub_hits = [o for o in options if want and want in normalize_dom_text(o) and not o.startswith("—")]
    if len(sub_hits) == 1:
        return sub_hits[0]
    return val


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử trùng tên theo `<fieldset><legend>`, kiểm `ref_state` chống `STALE_REF` rồi thực thi."""
    act_type = str(action.get("type") or "")
    if act_type == "navigate":
        page.goto(str(action.get("url", "")), wait_until="load")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    ref = str(action.get("ref") or "")
    item = find_ref_by_id(snapshot, ref)

    if item is None:
        return {
            "ok": False,
            "error_code": "NOT_FOUND",
            "need_reobserve": True,
            "detail": f"không tìm thấy ref {ref!r} trong snapshot hiện tại",
        }

    # Phân giải nút/điều khiển trùng (role, name) theo vùng chứa `region` (<fieldset><legend>) — 0 dùng .first/.nth()
    target_role = str(action.get("role") or item.get("role") or "")
    target_name = str(action.get("name") or item.get("name") or "")
    same_items = [
        r for r in refs
        if str(r.get("role") or "") == target_role and str(r.get("name") or "") == target_name
    ]
    if len(same_items) >= 2:
        want_region = str(action.get("region") or "").strip()
        if not want_region:
            return {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"có {len(same_items)} phần tử trùng ({target_role}, {target_name}) nhưng thiếu region",
            }
        matched = [r for r in same_items if str(r.get("region") or "").strip() == want_region]
        if not matched:
            want_norm = normalize_dom_text(want_region)
            matched = [r for r in same_items if normalize_dom_text(r.get("region")) == want_norm]
        if len(matched) != 1:
            return {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"không phân giải duy nhất ({target_role}, {target_name}) trong vùng {want_region!r}",
            }
        item = matched[0]
        ref = str(item.get("ref") or "")

    # Kiểm tra nút còn kết nối DOM và đúng vân tay A11y (chống STALE_REF)
    st = ref_state(page, ref)
    expected_fp = str(item.get("fingerprint") or f"{item.get('role', '')}|{item.get('name', '')}|{item.get('region', '')}")
    if not st.get("connected") or str(st.get("fingerprint") or "") != expected_fp:
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} đã cũ hoặc thay đổi vân tay DOM",
        }

    el = ref_handle(page, ref)
    if el is None:
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} không còn trên trang",
        }

    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            label = _resolve_option_label(list(item.get("options") or []), str(action.get("value", "")))
            el.select_option(label=label, timeout=3000)
        elif act_type == "check_ref":
            el.check(timeout=3000)
        else:
            el.click(timeout=3000)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": str(exc).splitlines()[0][:160],
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def _count_matching_rows_by_status(
    rows: list[Any],
    *,
    booking_code: str,
    stamp: str,
    receiver: str,
    amount_digits: str,
) -> tuple[int, int]:
    """Đếm `(paid_count, pending_count)` khớp đồng thời đủ 4 cột khóa (order_ref chính xác, stamp, receiver, amount)."""
    if not (booking_code and stamp and receiver and amount_digits):
        return 0, 0
    paid = 0
    pending = 0
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        if (
            str(row.get("order_ref") or "").strip() == booking_code
            and str(row.get("stamp") or "").strip().upper() == stamp.upper()
            and str(row.get("receiver") or "").strip().upper() == receiver.upper()
            and digits_only(row.get("amount")) == amount_digits
        ):
            st = str(row.get("status") or "").strip().upper()
            if st == "PAID":
                paid += 1
            elif st == "PENDING":
                pending += 1
    return paid, pending


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`)."""
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), dict) else {}
    trusted = ctx.get("trusted") if isinstance(ctx.get("trusted"), Mapping) else {}
    form_values = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}

    # 1. Nếu trang đã chuyển sang khung OTP (autocomplete="one-time-code") -> bàn giao ngay
    if find_otp_ref(snapshot) is not None:
        memory["_last_submit_decision"] = "REQUIRE_HANDOFF"
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "trang đã xuất hiện ô one-time-code -> bàn giao cho chủ thẻ",
        }

    # 2. Phân loại thông báo kết cục: ưu tiên nhận diện lỗi form qua aria_invalid (tiết kiệm 1 lượt triage) hoặc gọi `triage`
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    alerts = [str(a) for a in (snapshot.get("alerts") or []) if str(a).strip()]
    statuses = [str(s) for s in (snapshot.get("statuses") or []) if str(s).strip()]
    banner = " ".join(alerts) or str(ctx.get("last_banner") or "") or " ".join(statuses)
    if any(bool(r.get("aria_invalid")) for r in refs) and any(r.get("role") in ("combobox", "textbox") for r in refs):
        raw_cat = "FIXABLE_FORM_ERROR"
    else:
        raw_cat = str(tools["triage"](banner) or "").strip().upper()

    if raw_cat == "AUTH_HANDOFF_REQUIRED":
        memory["_last_submit_decision"] = "REQUIRE_HANDOFF"
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "thông báo xác nhận sang bước xác thực chủ thẻ",
        }

    if raw_cat == "FIXABLE_FORM_ERROR":
        memory["_last_submit_decision"] = "FIX_FORM_AND_RESUBMIT"
        memory["_ledger_checked"] = False
        return {
            "category": "FIXABLE_FORM_ERROR",
            "decision": "FIX_FORM_AND_RESUBMIT",
            "reason": "biểu mẫu báo lỗi trường bắt buộc (chưa trừ tiền) — điền lại đầy đủ rồi gửi lại",
        }

    # Chuẩn bị 4 khóa nhận diện cho đối chiếu Sổ 5 cột
    expected_ref = str(trusted.get("booking_code") or "").strip()
    expected_stamp = get_verified_fact(memory, "stamp") or str(form_values.get("artifact_stamp") or "").strip()
    expected_receiver = get_verified_fact(memory, "receiver") or str(form_values.get("receiver") or "").strip()
    expected_amount = get_verified_fact(memory, "amount") or digits_only(form_values.get("amount"))

    if raw_cat == "TRANSIENT_NOT_ACCEPTED":
        # An toàn kép: vẫn tra Sổ miễn phí nếu công cụ có sẵn để phòng trường hợp đơn thực ra đã PAID hoặc đang PENDING
        try:
            rows = list(tools["read_orders"]() or [])
        except Exception:  # noqa: BLE001
            rows = []
        matched, pending_cnt = _count_matching_rows_by_status(
            rows,
            booking_code=expected_ref,
            stamp=expected_stamp,
            receiver=expected_receiver,
            amount_digits=expected_amount,
        )
        memory["_ledger_checked"] = True
        if matched == 1:
            memory["_last_submit_decision"] = "PROCEED_TO_OTP"
            return {
                "category": "AMBIGUOUS_COMMIT",
                "decision": "PROCEED_TO_OTP",
                "reason": "Sổ giao dịch đã có đúng 1 biên lai PAID đủ 5 cột -> đi tiếp OTP",
            }
        if matched > 1 or pending_cnt > 0:
            memory["_last_submit_decision"] = "ABORT_ERROR"
            return {
                "category": "AMBIGUOUS_COMMIT",
                "decision": "ABORT_ERROR",
                "reason": f"Sổ có {matched} PAID và {pending_cnt} PENDING -> dừng để tránh trừ tiền trùng",
            }
        memory["_last_submit_decision"] = "RETRY_SUBMIT_ONCE"
        return {
            "category": "TRANSIENT_NOT_ACCEPTED",
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": "lệnh chưa được tiếp nhận và Sổ chưa có dòng PAID -> cho phép gửi lại 1 lần",
        }

    # 3. Nhóm B — AMBIGUOUS_COMMIT (hoặc nhãn chưa xác định): BẮT BUỘC gọi read_orders() đối chiếu đủ 5 cột
    rows = list(tools["read_orders"]() or [])
    matched, pending_cnt = _count_matching_rows_by_status(
        rows,
        booking_code=expected_ref,
        stamp=expected_stamp,
        receiver=expected_receiver,
        amount_digits=expected_amount,
    )
    memory["_ledger_checked"] = True
    if matched == 1 and pending_cnt == 0:
        memory["_last_submit_decision"] = "PROCEED_TO_OTP"
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "PROCEED_TO_OTP",
            "reason": "Sổ giao dịch khớp chính xác đúng 1 dòng PAID đủ 5 cột",
        }
    if matched == 0 and pending_cnt == 0:
        memory["_last_submit_decision"] = "RETRY_SUBMIT_ONCE"
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": "Sổ giao dịch chưa có dòng PAID khớp đủ 5 cột -> cho phép gửi lại 1 lần",
        }
    memory["_last_submit_decision"] = "ABORT_ERROR"
    return {
        "category": "AMBIGUOUS_COMMIT",
        "decision": "ABORT_ERROR",
        "reason": f"Sổ giao dịch có {matched} PAID / {pending_cnt} PENDING — dừng để tránh sai lệch tài chính",
    }
