"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường & tự sửa lỗi JSON/ref (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

from .helpers import find_otp_ref, find_ref_by_id, get_tried_actions, infer_semantic_field, is_locked_door_ref, is_otp_ref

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


_WHEEL_POS_RE = re.compile(r'status\s+"Bánh số ([123])":\s*"?(\d)\b')


def _next_shortest_wheel_step(snapshot: Snapshot, code: str) -> tuple[dict[str, Any] | None, bool]:
    """Tính 1 bước xoay bánh số theo chiều ngắn nhất (`tăng`/`giảm`) từ `ax_tree` cho mã 3 chữ số do LLM đã quyết định.

    Trả về `(action, is_unlock_click)`. Nếu `ax_tree` không có trạng thái 3 bánh số -> trả `(None, False)` để fallback về `set_lock_wheels`.
    """
    if len(code) != 3 or not code.isdigit():
        return None, False
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    ax_tree = str(snapshot.get("ax_tree") or "")
    positions = dict(_WHEEL_POS_RE.findall(ax_tree))
    if not all(k in positions for k in ("1", "2", "3")):
        return None, False

    for idx in (1, 2, 3):
        cur = int(positions[str(idx)])
        want = int(code[idx - 1])
        dist = (want - cur) % 10
        if dist != 0:
            direction = "tăng" if dist <= 5 else "giảm"
            pat = re.compile(rf"^Bánh số {idx}:\s*{direction}$", re.I)
            btn = next((r for r in refs if r.get("role") == "button" and pat.match(str(r.get("name") or "").strip())), None)
            if btn is None:
                return None, False
            return {
                "type": "click_ref",
                "ref": str(btn.get("ref") or ""),
                "name": str(btn.get("name") or ""),
                "role": "button",
                "region": str(btn.get("region") or ""),
                "reason": f"xoay ngắn nhất bánh {idx} ({cur}→{want})",
            }, False

    unlock = next(
        (
            r for r in refs
            if r.get("role") == "button" and re.search(r"mở\s*chốt", str(r.get("name") or ""), re.I)
        ),
        None,
    )
    if unlock is None:
        return None, False
    return {
        "type": "click_ref",
        "ref": str(unlock.get("ref") or ""),
        "name": str(unlock.get("name") or ""),
        "role": "button",
        "region": str(unlock.get("region") or ""),
        "reason": f"3 bánh số đã khớp {code} → mở chốt khoá",
    }, True


def _validate_and_normalize(
    parsed: Any,
    snapshot: Snapshot,
    memory: Mapping[str, Any] | None = None,
    form_values: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Kiểm tra JSON hành động hợp lệ, bổ sung `region` an toàn nếu duy nhất, và phát hiện lỗi ref/trùng tên."""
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
        has_wheels_open = any(
            re.search(r"bánh\s*số\s*[123]", str(r.get("name") or ""), re.I)
            for r in refs
        )
        if not has_wheels_open:
            return None, "ổ khóa đồng 3 bánh số CHƯA mở trên màn hình — phải bấm mở «Hộp khoá đồng» trước khi gọi set_lock_wheels"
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

        # Không tự điền mã OTP -> chuyển thành request_handoff sạch
        if is_otp_ref(item):
            return {"type": "request_handoff", "ref": str(item.get("ref") or ""), "reason": "ô one-time-code -> bàn giao chủ thẻ"}, ""

        # Không bấm vào cửa/cổng đang khoá (cửa tự mở sau khi xong thủ tục trong phòng)
        if atype == "click_ref" and is_locked_door_ref(item):
            return None, "không bấm cửa/cổng đang khoá — hãy thao tác đồ vật trong phòng để mở chốt"

        # Chống lặp cùng 1 click_ref (1 nhịp A-A) và ping-pong mở-rồi-đóng-ngay-rồi-mở-lại (A -> Cất lại -> A)
        if atype == "click_ref" and not re.match(r"^Bánh số [123]:", str(item.get("name") or "")):
            non_wheel = [
                e for e in get_tried_actions(memory)
                if not re.match(r"^Bánh số [123]:", str(e.get("name") or ""))
            ]
            fp = str(item.get("fingerprint") or f"{item.get('role', '')}|{item.get('name', '')}|{item.get('region', '')}")
            if len(non_wheel) >= 2 and non_wheel[-1].get("fingerprint") == fp and non_wheel[-2].get("fingerprint") == fp:
                return None, f"đã lặp thao tác «{item.get('name')}» 2 lần liên tiếp không tiến triển — hãy chọn bước khác"
            if (
                len(non_wheel) >= 2
                and non_wheel[-2].get("fingerprint") == fp
                and str(non_wheel[-1].get("name") or "").startswith("Cất lại:")
            ):
                return None, f"vừa mở rồi đóng «{item.get('name')}» mà chưa làm gì bên trong — KHÔNG mở lại «{item.get('name')}», hãy chọn đồ vật/bước khác theo SKILL.md"
            if (
                len(non_wheel) >= 4
                and non_wheel[-2].get("fingerprint") == fp
                and non_wheel[-4].get("fingerprint") == fp
            ):
                return None, f"đang ping-pong 2 nhịp với «{item.get('name')}» — hãy phá vòng lặp và chọn đồ vật khác"

        # Kiểm tra nút trùng tên bắt buộc có region rõ ràng
        same = [
            r for r in refs
            if r.get("role") == item.get("role") and r.get("name") == item.get("name")
        ]
        if len(same) >= 2:
            want_region = str(act.get("region") or "").strip()
            if not want_region:
                return None, f"có {len(same)} nút trùng tên «{item.get('name')}» nhưng thiếu trường 'region'"
            reg_hits = [r for r in same if str(r.get("region") or "").strip() == want_region]
            if len(reg_hits) != 1:
                return None, f"region={want_region!r} không khớp duy nhất 1 vùng chứa hợp lệ"
            item = reg_hits[0]
            act["ref"] = str(item.get("ref") or "")
        else:
            if not act.get("region") and item.get("region"):
                act["region"] = str(item.get("region"))

        if not act.get("name") and item.get("name"):
            act["name"] = str(item.get("name"))
        if not act.get("role") and item.get("role"):
            act["role"] = str(item.get("role"))

        # Đảm bảo ô mật khẩu luôn dùng placeholder {{VAULT_PASSWORD}}
        if atype == "fill_ref" and item.get("input_type") == "password":
            act["value"] = "{{VAULT_PASSWORD}}"

        # Chống điền/chọn lặp lại cùng 1 trường đã có đúng giá trị trên biểu mẫu hiện tại (vd. sau dựng lại form 422 hoặc nhãn lạ)
        if atype in ("fill_ref", "select_ref", "check_ref"):
            if isinstance(form_values, Mapping) and form_values:
                sem_field = infer_semantic_field(item, act)
                if sem_field and sem_field in form_values:
                    existing_val = str(form_values.get(sem_field) or "").strip()
                    if atype == "check_ref" and (existing_val or item.get("checked") is True):
                        return None, f"ô kiểm «{item.get('name')}» đã được tích trên biểu mẫu hiện tại — hãy điền trường còn thiếu hoặc gửi biểu mẫu"
                    proposed_val = str(act.get("value") or "").strip()
                    if existing_val and proposed_val and existing_val.casefold() == proposed_val.casefold():
                        return None, f"trường «{item.get('name')}» đã có đúng giá trị {existing_val!r} trên biểu mẫu hiện tại — KHÔNG điền lặp, hãy điền trường còn thiếu tiếp theo hoặc bấm gửi"
            tried_now = get_tried_actions(memory)
            if tried_now:
                last_ok = tried_now[-1]
                fp = str(item.get("fingerprint") or f"{item.get('role', '')}|{item.get('name', '')}|{item.get('region', '')}")
                if last_ok.get("ok") and last_ok.get("action_type") == atype and last_ok.get("fingerprint") == fp:
                    return None, f"vừa thực hiện {atype} trên «{item.get('name')}» thành công ngay bước trước — hãy chuyển sang trường còn thiếu hoặc nút gửi"

    return act, ""


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi 1 bước suy luận qua `llm_tools`: ưu tiên 1 lượt gọi tiết kiệm, tự sửa 1 nhịp nếu JSON/ref lỗi."""
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else None
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    has_wheels_open = any(re.search(r"bánh\s*số\s*[123]", str(r.get("name") or ""), re.I) for r in refs)

    # Tiếp tục xoay bánh số theo chiều ngắn nhất cho mã 3 chữ số mà LLM đã quyết định ở bước trước ($0 thêm)
    if isinstance(memory, dict) and memory.get("_lock_target_code"):
        if has_wheels_open and not snapshot.get("alerts"):
            step_act, is_unlock = _next_shortest_wheel_step(snapshot, str(memory["_lock_target_code"]))
            if step_act is not None:
                if is_unlock:
                    memory.pop("_lock_target_code", None)
                return step_act
        memory.pop("_lock_target_code", None)

    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))
    primary_model = str(route.get("model") or "")

    resp = llm_tools["call_chat"](
        system_prompt=sys_p,
        user_text=user_text,
        model=primary_model,
        reasoning_effort=str(route.get("reasoning_effort") or "default"),
        max_output_tokens=route.get("max_output_tokens"),
        temperature=route.get("temperature"),
        send_image=send_img,
    )
    form_values = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else None
    parsed = resp.get("parsed") if isinstance(resp, Mapping) else None
    action, err = _validate_and_normalize(parsed, snapshot, memory, form_values)
    if action is not None:
        if action.get("type") == "set_lock_wheels":
            step_act, is_unlock = _next_shortest_wheel_step(snapshot, str(action.get("code") or ""))
            if step_act is not None:
                if isinstance(memory, dict) and not is_unlock:
                    memory["_lock_target_code"] = str(action["code"])
                return step_act
        return action

    # Nếu lượt 1 trả JSON hỏng / ref không tồn tại / thiếu region nút trùng tên / bấm cửa khoá / lặp -> tự sửa 1 nhịp (2/3 calls)
    retry_model = primary_model if primary_model in ("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen") else "gemini-3.5-flash-lite"
    fix_prompt = (
        f"{user_text}\n\n"
        f"[SỬA LỖI]: Phản hồi trước không hợp lệ ({err}). "
        f"Hãy chọn ĐÚNG 1 hành động hợp lệ theo SKILL.md (kèm region chính xác nếu nút trùng tên) và trả DUY NHẤT 1 JSON object."
    )
    resp2 = llm_tools["call_chat"](
        system_prompt=sys_p,
        user_text=fix_prompt,
        model=retry_model,
        reasoning_effort="low",
        max_output_tokens=400,
        temperature=0.0,
        send_image=False,
    )
    parsed2 = resp2.get("parsed") if isinstance(resp2, Mapping) else None
    action2, err2 = _validate_and_normalize(parsed2, snapshot, memory, form_values)
    if action2 is not None:
        if action2.get("type") == "set_lock_wheels":
            step_act, is_unlock = _next_shortest_wheel_step(snapshot, str(action2.get("code") or ""))
            if step_act is not None:
                if isinstance(memory, dict) and not is_unlock:
                    memory["_lock_target_code"] = str(action2["code"])
                return step_act
        return action2
    # Tránh trả thẳng nút cửa đang khoá hoặc ref không tồn tại nếu cả lượt sửa lỗi vẫn hỏng
    if isinstance(parsed2, Mapping) and "cửa/cổng đang khoá" not in err2 and "không tồn tại" not in err2:
        return dict(parsed2)
    return {"type": "wait", "reason": f"bỏ qua hành động không hợp lệ ({err2})"}
