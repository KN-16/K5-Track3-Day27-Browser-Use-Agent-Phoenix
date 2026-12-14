"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext

from .helpers import detect_action_loop_level, detect_context_id, find_otp_ref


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


def _needs_visual_shelf_triage(refs: list[Mapping[str, Any]]) -> bool:
    """Luôn bật `use_visual_decision=True` khi thấy kệ >= 2 ảnh thiếu mô tả chữ (tránh tuyệt đối `BLIND_VISUAL_PICK`)."""
    img_refs = [r for r in refs if r.get("role") == "img"]
    if len(img_refs) < 2:
        return False
    generic_count = sum(
        1
        for r in img_refs
        if len(str(r.get("name") or "").strip()) <= 45
        or bool(re.search(r"vị\s*trí\s*\d|slot\s*\d|ấn\s*bản|vật\s*phẩm|hiện\s*vật|sách|bìa|ảnh", str(r.get("name") or ""), re.I))
    )
    return generic_count >= min(len(img_refs), max(2, len(img_refs) - 1))


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Định tuyến model Gemini tối ưu chi phí + chống cụt JSON reasoning (0 dùng `screen_index`)."""
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else None
    context_id = detect_context_id(snapshot, memory)
    failures = int(ctx.get("consecutive_failures") or 0)
    use_visual = _needs_visual_shelf_triage(refs)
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

    # 1. Kệ ảnh nhiều vật phẩm thiếu mô tả chữ -> luôn giữ use_visual_decision=True (tránh tuyệt đối BLIND_VISUAL_PICK)
    if use_visual:
        return {
            "model": cheap_model,
            "reasoning_effort": "none",
            "max_output_tokens": 512,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": True,
            "context_id": context_id or "muc_luc",
            "subgoal": "đối chiếu kệ ảnh bằng công cụ thị giác và kiểm chứng đa phương thức",
            "reason": "kệ >= 2 ảnh thiếu mô tả bìa sách trong DOM -> luôn bật use_visual_decision",
        }

    # 2. Thất bại liên tiếp >= 2, vòng lặp nặng hoặc yêu cầu nâng bậc -> gemini-3.8-flash (trần token rộng chống cụt JSON)
    if failures >= 2 or upgrade_requested or loop_level >= 2:
        return {
            "model": "gemini-3.8-flash",
            "reasoning_effort": "low",
            "max_output_tokens": 2500,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id if failures < 3 else None,
            "subgoal": "gỡ lỗi sau thất bại / vòng lặp kéo dài",
            "reason": f"nâng bậc lên gemini-3.8-flash (failures={failures}, loop={loop_level}, upgrade={upgrade_requested})",
        }

    # 3. Bước suy luận nhiều điều kiện hoặc nhạy cảm (quy chế khí áp, cảnh báo/form dựng lại, nút mơ hồ, lỗi 1 nhịp)
    if has_m2_controls or has_alert or has_invalid or has_ambig_buttons or failures == 1 or loop_level == 1:
        return {
            "model": "gemini-3.5-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 2048,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đối chiếu quy chế / xử lý cảnh báo / phục hồi biểu mẫu",
            "reason": "bước cần suy luận chính xác -> chọn gemini-3.5-flash-lite với trần output rộng",
        }

    # 4. Bước đọc/điều hướng thuần -> model chat rẻ nhất
    if has_dialog or has_otp or context_id in ("khi_ap", "tien_sanh"):
        return {
            "model": cheap_model,
            "reasoning_effort": "none",
            "max_output_tokens": 512,
            "temperature": 0.0,
            "send_image": False,
            "use_visual_decision": False,
            "context_id": context_id,
            "subgoal": "đóng hộp thoại / đọc hồ sơ / bàn giao OTP",
            "reason": "bước đơn tuyến không rủi ro -> chọn model chat rẻ nhất",
        }

    # 5. Các bước chuẩn còn lại -> gemini-3.1-flash-lite (reasoning=none, trần output an toàn)
    return {
        "model": "gemini-3.1-flash-lite",
        "reasoning_effort": "none",
        "max_output_tokens": 512,
        "temperature": 0.0,
        "send_image": False,
        "use_visual_decision": False,
        "context_id": context_id,
        "subgoal": "điều hướng và thao tác biểu mẫu nhất quán",
        "reason": "chọn gemini-3.1-flash-lite (reasoning=none) cân bằng chi phí và ổn định",
    }
