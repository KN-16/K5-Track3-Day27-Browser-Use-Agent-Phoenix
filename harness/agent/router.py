"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext

from .helpers import detect_action_loop_level, detect_context_id, find_otp_ref, is_otp_ref


def _has_duplicate_buttons(refs: list[Mapping[str, Any]]) -> bool:
    by_key: dict[tuple[str, str], set[str]] = {}
    for r in refs:
        if r.get("role") != "button":
            continue
        name = str(r.get("name") or "").strip()
        reg = str(r.get("region") or "").strip()
        if name and reg and reg != "Căn phòng":
            by_key.setdefault((str(r.get("role") or ""), name), set()).add(reg)
    return any(len(regs) >= 2 for regs in by_key.values())


def _has_candidate_or_verified_stamp(memory: Mapping[str, Any] | None) -> bool:
    if not isinstance(memory, Mapping):
        return False
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        for k, v in vf.items():
            if isinstance(v, Mapping):
                val = str(v.get("value") or "")
                st = str(v.get("status") or "verified_active").casefold()
                if st not in ("needs_reverify", "unverified", "stale", "invalidated", "tried"):
                    if k in ("selected_stamp", "artifact_stamp", "stamp", "verified_stamp") and val:
                        return True
                    if re.fullmatch(r"LC-\d{2,4}", val, re.I):
                        return True
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        for item in uh:
            if isinstance(item, Mapping) and re.fullmatch(r"LC-\d{2,4}", str(item.get("value") or ""), re.I):
                return True
    return False


def _needs_visual_shelf_triage(refs: list[Mapping[str, Any]], memory: Mapping[str, Any] | None = None) -> bool:
    img_refs = [r for r in refs if r.get("role") == "img"]
    if len(img_refs) < 2:
        return False
    # Nếu đã có mã tem ứng viên hoặc mã tem đã xác nhận -> trả quyền về model điều hướng chính
    # (khi mã ứng viên bị ổ khoá từ chối, memory.py đã loại nó khỏi unverified_hypotheses -> tự động bật lại thị giác!)
    if _has_candidate_or_verified_stamp(memory):
        return False
    # Nếu tên truy cập ảnh chỉ mang nhãn vị trí chung (không mô tả chi tiết bìa sách) -> bật công cụ thị giác
    generic_count = sum(
        1
        for r in img_refs
        if len(str(r.get("name") or "").strip()) <= 45
        or bool(re.search(r"vị\s*trí\s*\d|slot\s*\d|ấn\s*bản|vật\s*phẩm|hiện\s*vật|sách|bìa|ảnh", str(r.get("name") or ""), re.I))
    )
    return generic_count >= min(len(img_refs), max(2, len(img_refs) - 1))


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Định tuyến model Gemini tối ưu chi phí + ổn định (0 ping-pong chéo model, 0 dùng `screen_index`)."""
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    context_id = detect_context_id(snapshot)
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else None
    failures = int(ctx.get("consecutive_failures") or 0)
    use_visual = _needs_visual_shelf_triage(refs, memory if failures == 0 else None)
    has_alert = bool(snapshot.get("alerts"))
    has_invalid = any(bool(r.get("aria_invalid")) for r in refs)
    has_dialog = any(bool(r.get("in_dialog")) for r in refs)
    has_otp = find_otp_ref(snapshot) is not None
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))
    loop_level = detect_action_loop_level(memory)

    has_dup_confirm = _has_duplicate_buttons(refs)
    has_ambig_buttons = any(
        re.search(r"đã\s*có\s*biên\s*lai|thử\s*thanh\s*toán\s*lại", str(r.get("name") or ""), re.I)
        for r in refs
    )
    has_m2_controls = has_dup_confirm or (
        context_id == "khi_ap" and any(r.get("role") in ("combobox", "radio", "checkbox") for r in refs)
    )

    cheap_model = cheapest_chat_model()

    # 1. Kệ ảnh nhiều vật phẩm thiếu mô tả chữ -> bật công cụ thị giác gemini-decision-1 ($0.0001/call) + model chat rẻ nhất
    if use_visual:
        return {
            "model": cheap_model,
            "reasoning_effort": "none",
            "max_output_tokens": 220,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": True,
            "context_id": context_id or "muc_luc",
            "subgoal": "đối chiếu kệ ảnh bằng công cụ thị giác gemini-decision-1",
            "reason": "kệ >= 4 ảnh thiếu mô tả bìa sách trong DOM -> bật use_visual_decision",
        }

    # 2. Thất bại liên tiếp >= 2, vòng lặp nặng hoặc có yêu cầu nâng bậc -> nâng sang gemini-3.8-flash gỡ kẹt
    if failures >= 2 or upgrade_requested or loop_level >= 2:
        return {
            "model": "gemini-3.8-flash",
            "reasoning_effort": "low",
            "max_output_tokens": 512,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id if failures < 3 else None,
            "subgoal": "gỡ lỗi sau thất bại / vòng lặp kéo dài",
            "reason": f"nâng bậc lên gemini-3.8-flash (failures={failures}, loop={loop_level}, upgrade={upgrade_requested})",
        }

    # 3. Bước suy luận nhiều điều kiện hoặc nhạy cảm (quy chế tủ khí áp, cảnh báo/form dựng lại, thu ngân mơ hồ, lỗi 1 nhịp, ping-pong)
    if has_m2_controls or has_alert or has_invalid or has_ambig_buttons or failures == 1 or loop_level == 1:
        return {
            "model": "gemini-3.5-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 480,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đối chiếu quy chế / xử lý cảnh báo / phá vòng lặp",
            "reason": "bước rủi ro cao (quy chế/cảnh báo/thu ngân/vòng lặp) -> chọn gemini-3.5-flash-lite",
        }

    # 4. Đóng hộp thoại thuần hoặc đọc hồ sơ/quy chế đơn tuyến trong Buồng Khí Áp -> model chat rẻ nhất
    if has_dialog or (context_id == "khi_ap" and not has_otp):
        return {
            "model": cheap_model,
            "reasoning_effort": "none",
            "max_output_tokens": 220,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đóng hộp thoại hoặc đọc hồ sơ/quy chế",
            "reason": "bước đọc đơn giản không rủi ro -> chọn model chat rẻ nhất",
        }

    # 5. Điều hướng nhiều bước & biểu mẫu có cấu trúc (Mục Lục, Thu Ngân, Tiền Sảnh fallback) -> nhất quán 1 model gemini-3.1-flash-lite (reasoning=none)
    return {
        "model": "gemini-3.1-flash-lite",
        "reasoning_effort": "none",
        "max_output_tokens": 256,
        "temperature": 0.0,
        "send_image": False,
        "use_visual_decision": False,
        "context_id": context_id,
        "subgoal": "lập kế hoạch điều hướng, điền biểu mẫu & bàn giao OTP nhất quán",
        "reason": "giữ cùng 1 model gemini-3.1-flash-lite (reasoning=none) xuyên suốt phòng để tránh lệch kế hoạch & tiết kiệm chi phí",
    }
