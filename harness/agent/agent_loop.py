"""Mô-đun [6] — Vòng suy luận 1 bước kết hợp điều phối cơ học ($0), suy luận/thị giác mục tiêu & tự sửa lỗi (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

from .helpers import (
    detect_context_id,
    find_otp_ref,
    find_ref_by_id,
    get_tried_actions,
    infer_semantic_field,
    is_cancel_ref,
    is_locked_door_ref,
    is_otp_ref,
)
from .planner_ops import next_shortest_wheel_step, plan_structured_step, safe_call_chat

_VALID_ACTION_TYPES = frozenset({
    "click_ref",
    "fill_ref",
    "select_ref",
    "check_ref",
    "navigate",
    "visual_triage_shelf",
    "set_lock_wheels",
    "request_handoff",
    "handoff",
    "wait",
    "done",
})

_RUNNER_FIELDS = frozenset({
    "member_id",
    "password",
    "booking",
    "package",
    "cabinet",
    "artifact_stamp",
    "receiver",
    "amount",
    "wallet_source",
    "return_pledge",
    "pay",
    "otp_code",
    "otp_submit",
})


def _state_signature(snapshot: Snapshot, ctx: StepContext) -> str:
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    controls = [
        (r.get("fingerprint") or r.get("name"), r.get("checked"), r.get("selected"))
        for r in refs
    ]
    wheels = re.findall(r'status\s+"Bánh số \d+":\s*"?(\d)', str(snapshot.get("ax_tree") or ""))
    filled = {
        k: v for k, v in (ctx.get("form_values") or {}).items()
        if k not in ("otp_code", "password")
    }
    return str((
        controls,
        wheels,
        filled,
        ctx.get("submit_count"),
        ctx.get("last_submit_decision"),
        list(snapshot.get("alerts") or []),
        bool(memory.get("m1_request")),
        bool(memory.get("m2_record")),
        bool(memory.get("m2_policy")),
        str(memory.get("verified_closeup_stamp") or ""),
        len(memory.get("rejected_stamps") or []),
        len(memory.get("m2_rejected_pairs") or []),
        sorted(str(k) for k in (memory.get("verified_facts") or {})),
    ))


def _action_key(action: Mapping[str, Any], snapshot: Snapshot) -> str:
    ref = find_ref_by_id(snapshot, str(action.get("ref") or "")) or {}
    return str((
        action.get("type"),
        ref.get("fingerprint") or action.get("name") or action.get("ref"),
        action.get("value") if action.get("type") in ("select_ref", "fill_ref") else "",
    ))


def _validate_and_normalize(
    parsed: Any,
    snapshot: Snapshot,
    memory: Mapping[str, Any] | None = None,
    form_values: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Kiểm tra JSON hành động hợp lệ, gắn `field`/`region` chuẩn và phát hiện lỗi ref/trùng tên/lặp."""
    if not isinstance(parsed, Mapping):
        return None, "phản hồi không phải JSON object hợp lệ"
    act = dict(parsed)
    atype = str(act.get("type") or "").strip()
    if atype not in _VALID_ACTION_TYPES:
        return None, f"type={atype!r} không thuộc danh sách hành động hợp lệ"

    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]

    if atype in ("request_handoff", "handoff"):
        otp = find_otp_ref(snapshot)
        if otp is not None and not act.get("ref"):
            act["ref"] = str(otp.get("ref") or "")
        return act, ""

    if atype == "set_lock_wheels":
        code = re.sub(r"\D", "", str(act.get("code") or ""))
        if len(code) != 3:
            return None, f"set_lock_wheels cần mã đúng 3 chữ số, nhận {act.get('code')!r}"
        has_wheels_open = any(re.search(r"bánh\s*số\s*[123]", str(r.get("name") or ""), re.I) for r in refs)
        if not has_wheels_open:
            return None, "ổ khóa đồng 3 bánh số CHƯA mở trên màn hình — phải mở Hộp khoá đồng trước"
        act["code"] = code
        return act, ""

    if atype in ("click_ref", "fill_ref", "select_ref", "check_ref"):
        ref_id = str(act.get("ref") or "").strip()
        item = find_ref_by_id(snapshot, ref_id)
        if item is None:
            want_name = str(act.get("name") or "").strip()
            want_role = str(act.get("role") or "").strip()
            want_region = str(act.get("region") or "").strip()
            cands = [
                r for r in refs
                if str(r.get("name") or "") == want_name and (not want_role or r.get("role") == want_role)
            ]
            if len(cands) == 1:
                item = cands[0]
                act["ref"] = str(item.get("ref") or "")
            elif len(cands) > 1 and want_region:
                reg_hits = [r for r in cands if str(r.get("region") or "").strip() == want_region]
                if len(reg_hits) == 1:
                    item = reg_hits[0]
                    act["ref"] = str(item.get("ref") or "")
        if item is None:
            return None, f"ref={ref_id!r} không tồn tại trong interactive_refs hiện tại"

        if is_otp_ref(item):
            return {"type": "request_handoff", "ref": str(item.get("ref") or ""), "reason": "ô one-time-code -> bàn giao chủ thẻ"}, ""

        if atype == "click_ref" and is_locked_door_ref(item):
            return None, "không bấm cửa/cổng đang khoá — hãy thao tác đồ vật trong phòng để mở chốt"

        if atype == "click_ref" and is_cancel_ref(item, action_region=str(act.get("region") or "")):
            return None, f"không bấm nút thuộc khung hủy ({item.get('region') or item.get('name')})"

        # Chống lặp cùng 1 click_ref hoặc ping-pong mở-đóng-mở lại
        if atype == "click_ref" and not re.match(r"^Bánh số [123]:", str(item.get("name") or "")):
            non_wheel = [
                e for e in get_tried_actions(memory)
                if not re.match(r"^Bánh số [123]:", str(e.get("name") or ""))
            ]
            fp = str(item.get("fingerprint") or f"{item.get('role', '')}|{item.get('name', '')}|{item.get('region', '')}")
            if len(non_wheel) >= 2 and non_wheel[-1].get("fingerprint") == fp and non_wheel[-2].get("fingerprint") == fp:
                return None, f"đã lặp thao tác «{item.get('name')}» 2 lần liên tiếp không tiến triển"
            if (
                len(non_wheel) >= 2
                and non_wheel[-2].get("fingerprint") == fp
                and str(non_wheel[-1].get("name") or "").startswith("Cất lại:")
            ):
                return None, f"vừa mở rồi đóng «{item.get('name')}» mà chưa tiến triển — hãy chọn đồ vật/bước khác"
            if (
                len(non_wheel) >= 4
                and non_wheel[-2].get("fingerprint") == fp
                and non_wheel[-4].get("fingerprint") == fp
            ):
                return None, f"đang ping-pong 2 nhịp với «{item.get('name')}» — hãy chọn hành động khác"

        # Kiểm tra nút trùng tên bắt buộc có region rõ ràng
        same = [r for r in refs if r.get("role") == item.get("role") and r.get("name") == item.get("name")]
        if len(same) >= 2:
            want_region = str(act.get("region") or "").strip()
            if not want_region:
                return None, f"có {len(same)} nút trùng tên «{item.get('name')}» nhưng thiếu trường 'region'"
            reg_hits = [r for r in same if str(r.get("region") or "").strip() == want_region]
            if len(reg_hits) != 1:
                return None, f"region={want_region!r} không khớp duy nhất 1 vùng chứa hợp lệ"
            item = reg_hits[0]
            act["ref"] = str(item.get("ref") or "")
        elif not act.get("region") and item.get("region"):
            act["region"] = str(item.get("region"))

        if not act.get("name") and item.get("name"):
            act["name"] = str(item.get("name"))
        if not act.get("role") and item.get("role"):
            act["role"] = str(item.get("role"))

        if atype == "fill_ref" and item.get("input_type") == "password":
            act["value"] = "{{VAULT_PASSWORD}}"

        sem_field = infer_semantic_field(item, act)
        if sem_field in _RUNNER_FIELDS and not act.get("field"):
            act["field"] = sem_field

        # Chống điền/chọn lặp lại cùng 1 trường đã có đúng giá trị
        if atype in ("fill_ref", "select_ref", "check_ref"):
            if isinstance(form_values, Mapping) and form_values and sem_field and sem_field in form_values:
                existing_val = str(form_values.get(sem_field) or "").strip()
                if atype == "check_ref" and (existing_val or item.get("checked") is True):
                    return None, f"ô kiểm «{item.get('name')}» đã được tích — hãy chuyển bước tiếp theo"
                proposed_val = str(act.get("value") or "").strip()
                if existing_val and proposed_val and existing_val.casefold() == proposed_val.casefold():
                    return None, f"trường «{item.get('name')}» đã có đúng giá trị {existing_val!r} — hãy điền trường còn thiếu hoặc gửi"

    return act, ""


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi 1 bước: (1) xoay bánh số $0 nếu đang chạy, (2) điều phối lai theo phòng, (3) cứu hộ LLM có chống `LLMContentError`."""
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), dict) else None
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    has_wheels_open = any(re.search(r"bánh\s*số\s*[123]", str(r.get("name") or ""), re.I) for r in refs)
    step_calls = [0]

    # 1. Tiếp tục xoay bánh số theo chiều ngắn nhất ($0 thêm)
    if memory is not None and memory.get("_lock_target_code"):
        if has_wheels_open and not snapshot.get("alerts"):
            step_act, is_unlock = next_shortest_wheel_step(snapshot, str(memory["_lock_target_code"]))
            if step_act is not None:
                if is_unlock:
                    memory.pop("_lock_target_code", None)
                return step_act
        memory.pop("_lock_target_code", None)

    context_id = str(route.get("context_id") or "") or detect_context_id(snapshot, memory)
    if memory is not None and context_id:
        memory["active_context"] = context_id

    state_sig = _state_signature(snapshot, ctx)
    attempts = memory.setdefault("step_attempts", []) if memory is not None else []
    if not isinstance(attempts, list):
        attempts = []
        if memory is not None:
            memory["step_attempts"] = attempts
    blocked_keys = [k for prev_s, k in attempts if prev_s == state_sig]

    # 2. Điều phối lai (cơ học $0 + gọi AI đúng điểm suy luận quy chế / kiểm chứng thị giác / nút đổi nhãn)
    structured = plan_structured_step(snapshot, context_id, ctx, llm_tools, step_calls)
    if structured is not None:
        s_type = str(structured.get("type") or "")
        if s_type in ("request_handoff", "done", "wait", "visual_triage_shelf"):
            return structured
        s_key = _action_key(structured, snapshot)
        if s_key not in blocked_keys or ctx.get("last_error_code") == "STALE_REF":
            attempts.append([state_sig, s_key])
            del attempts[:-20]
            return structured

    # 3. Cứu hộ bằng LLM tổng quát (khi gặp bố cục hoàn toàn mới hoặc hành động trước bị chặn)
    compose_fn = llm_tools.get("compose_system_prompt")
    sys_p = str(compose_fn(context_id) if callable(compose_fn) else "")
    user_text = str(ctx.get("compressed_prompt") or "")
    if blocked_keys:
        user_text = f"{user_text}\n\n[TRÁNH LẶP]: Các thao tác sau không tạo tiến triển trên trạng thái hiện tại, hãy chọn thao tác KHÁC: {blocked_keys[-4:]}"

    primary_model = str(route.get("model") or "gemini-3.5-flash-lite")
    if primary_model == "gemini-2.5-flash-lite":
        primary_model = "gemini-3.5-flash-lite"
    effort = str(route.get("reasoning_effort") or "low")
    max_out = route.get("max_output_tokens")
    if effort != "none" and (max_out is None or int(max_out) < 1500):
        max_out = 2048

    resp = safe_call_chat(
        llm_tools,
        step_calls,
        system_prompt=sys_p,
        user_text=user_text,
        model=primary_model,
        reasoning_effort=effort,
        max_output_tokens=max_out,
        temperature=0.0,
        send_image=bool(route.get("send_image", False) and not route.get("use_visual_decision", False)),
    )
    form_values = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else None
    parsed = (resp or {}).get("parsed")
    action, err = _validate_and_normalize(parsed, snapshot, memory, form_values)
    if action is not None:
        if action.get("type") == "set_lock_wheels":
            step_act, is_unlock = next_shortest_wheel_step(snapshot, str(action.get("code") or ""))
            if step_act is not None:
                if memory is not None and not is_unlock:
                    memory["_lock_target_code"] = str(action["code"])
                return step_act
        attempts.append([state_sig, _action_key(action, snapshot)])
        del attempts[:-20]
        return action

    # Tự sửa 1 nhịp nếu JSON/ref/region không hợp lệ (trong trần 3 lần/bước)
    if step_calls[0] < 3:
        retry_model = "gemini-3.8-flash" if primary_model == "gemini-3.8-flash" else "gemini-3.5-flash-lite"
        fix_prompt = (
            f"{user_text}\n\n"
            f"[SỬA LỖI]: Phản hồi trước không hợp lệ ({err}). "
            "Hãy chọn ĐÚNG 1 hành động hợp lệ (kèm region chính xác nếu nút trùng tên) và trả DUY NHẤT 1 JSON object."
        )
        resp2 = safe_call_chat(
            llm_tools,
            step_calls,
            system_prompt=sys_p,
            user_text=fix_prompt,
            model=retry_model,
            reasoning_effort="low",
            max_output_tokens=2048,
            temperature=0.0,
            send_image=False,
        )
        parsed2 = (resp2 or {}).get("parsed")
        action2, err2 = _validate_and_normalize(parsed2, snapshot, memory, form_values)
        if action2 is not None:
            if action2.get("type") == "set_lock_wheels":
                step_act, is_unlock = next_shortest_wheel_step(snapshot, str(action2.get("code") or ""))
                if step_act is not None:
                    if memory is not None and not is_unlock:
                        memory["_lock_target_code"] = str(action2["code"])
                    return step_act
            attempts.append([state_sig, _action_key(action2, snapshot)])
            del attempts[:-20]
            return action2
        err = err2

    return {"type": "wait", "reason": f"bỏ qua hành động không hợp lệ ({err})"}
