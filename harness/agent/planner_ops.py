"""Điều phối lai ưu tiên vượt phòng 4/4 ($0 cơ học + suy luận/thị giác nâng bậc tới gemini-4-hydrogen, 0 deadlock) (`harness/agent/planner_ops.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

from .helpers import (
    active_panel,
    digits_only,
    ensure_memory_structure,
    find_otp_ref,
    get_tried_actions,
    get_verified_fact,
    infer_semantic_field,
    is_cancel_ref,
    is_locked_door_ref,
    is_otp_ref,
    normalize_dom_text,
    panel_for,
)

_WHEEL_POS_RE = re.compile(r'status\s+"Bánh số ([123])":\s*"?(\d)\b')
_FATAL_RUNTIME_ERRORS = frozenset({
    "BudgetExceededError",
    "StepCallCapError",
    "LLMInfraError",
    "LLMGraderParamError",
    "UnlistedModelError",
    "InvalidModelRoleError",
})
_PLACEHOLDER_OPT_RE = re.compile(r"^(?:[—–-]|chọn\b)", re.I)


def safe_call_chat(
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
    *,
    system_prompt: str,
    user_text: str,
    model: str,
    reasoning_effort: str = "none",
    max_output_tokens: int | None = 1024,
    temperature: float | None = 0.0,
    send_image: bool = False,
) -> dict[str, Any] | None:
    """Gọi `call_chat` an toàn: giữ nguyên lỗi hạ tầng/ngân sách, tự cứu 1 nhịp `LLMContentError` (JSON cụt/hỏng)."""
    call_fn = llm_tools.get("call_chat")
    if not callable(call_fn) or step_calls[0] >= 3:
        return None
    eff_reason = "low" if (model == "gemini-4-hydrogen" and reasoning_effort in ("", "none")) else reasoning_effort
    eff_max = max_output_tokens
    if eff_reason not in ("", "none") and (eff_max is None or eff_max < 1500):
        eff_max = 2048
    step_calls[0] += 1
    try:
        res = call_fn(
            system_prompt=system_prompt,
            user_text=user_text,
            model=model,
            reasoning_effort=eff_reason,
            max_output_tokens=eff_max,
            temperature=temperature,
            send_image=send_image,
        )
        return dict(res) if isinstance(res, Mapping) else None
    except Exception as exc:  # noqa: BLE001
        if type(exc).__name__ in _FATAL_RUNTIME_ERRORS:
            raise
        if step_calls[0] >= 3:
            return None
        step_calls[0] += 1
        retry_reason = "low" if model == "gemini-4-hydrogen" else "none"
        retry_max = 2500 if retry_reason != "none" else 1024
        try:
            res2 = call_fn(
                system_prompt=system_prompt,
                user_text=user_text + "\n\nCHỈ TRẢ VỀ ĐÚNG 1 JSON OBJECT NGẮN GỌN, KHÔNG KÈM CHỮ NGOÀI JSON.",
                model=model,
                reasoning_effort=retry_reason,
                max_output_tokens=retry_max,
                temperature=0.0,
                send_image=send_image,
            )
            return dict(res2) if isinstance(res2, Mapping) else None
        except Exception as exc2:  # noqa: BLE001
            if type(exc2).__name__ in _FATAL_RUNTIME_ERRORS:
                raise
            return None


def safe_call_decision(
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
    *,
    prompt_text: str,
    choices: dict[str, str],
    instructions: str,
    images: list[bytes] | None = None,
) -> dict[str, Any] | None:
    """Gọi `call_decision` an toàn (không vượt trần 3 lần/bước, không crash trên lỗi nội dung)."""
    call_fn = llm_tools.get("call_decision")
    if not callable(call_fn) or not choices or step_calls[0] >= 3:
        return None
    step_calls[0] += 1
    try:
        res = call_fn(
            prompt_text=prompt_text,
            choices=choices,
            instructions=instructions,
            images=images,
        )
        return dict(res) if isinstance(res, Mapping) else None
    except Exception as exc:  # noqa: BLE001
        if type(exc).__name__ in _FATAL_RUNTIME_ERRORS:
            raise
        return None


def _make_action(item: Mapping[str, Any] | None, *, value: str = "", field: str = "", reason: str = "") -> dict[str, Any] | None:
    if not isinstance(item, Mapping):
        return None
    role = str(item.get("role") or "")
    kind = {"button": "click_ref", "checkbox": "check_ref", "textbox": "fill_ref", "combobox": "select_ref"}.get(role)
    if not kind:
        return None
    if kind == "select_ref":
        opts = list(item.get("options") or [])
        if opts and value not in opts:
            return None
    act: dict[str, Any] = {
        "type": kind,
        "ref": str(item.get("ref") or ""),
        "name": str(item.get("name") or ""),
        "role": role,
        "region": str(item.get("region") or ""),
        "reason": reason or str(item.get("name") or kind),
    }
    sem = field or infer_semantic_field(item, act)
    if sem:
        act["field"] = sem
    if kind in ("fill_ref", "select_ref"):
        act["value"] = value
    return act


def _find_button(refs: list[Mapping[str, Any]], pattern: str, region: str = "") -> Mapping[str, Any] | None:
    rx = re.compile(pattern, re.I)
    rrx = re.compile(region, re.I) if region else None
    hits = [
        r for r in refs
        if r.get("role") == "button"
        and rx.search(str(r.get("name") or ""))
        and (rrx is None or rrx.search(str(r.get("region") or "")))
    ]
    return hits[0] if len(hits) == 1 else None


def _find_panel(refs: list[Mapping[str, Any]], key: str) -> Mapping[str, Any] | None:
    hits = [r for r in refs if panel_for(r) == key]
    return hits[0] if len(hits) == 1 else None


def _clean_options(item: Mapping[str, Any] | None) -> list[str]:
    if not isinstance(item, Mapping):
        return []
    return [
        str(o) for o in (item.get("options") or [])
        if str(o).strip() and not _PLACEHOLDER_OPT_RE.match(str(o).strip())
    ]


def _match_option(options: list[str], raw: str) -> str:
    val = str(raw or "").strip()
    if not val or not options:
        return ""
    if val in options:
        return val
    want = normalize_dom_text(val)
    exact = [o for o in options if normalize_dom_text(o) == want]
    if len(exact) == 1:
        return exact[0]
    sub = [o for o in options if want in normalize_dom_text(o) or normalize_dom_text(o) in want]
    if len(sub) == 1:
        return sub[0]
    return ""


def next_shortest_wheel_step(snapshot: Snapshot, code: str) -> tuple[dict[str, Any] | None, bool]:
    """Tính 1 bước xoay bánh số theo chiều ngắn nhất (`tăng`/`giảm`) từ `ax_tree` cho mã 3 chữ số."""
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
            btn = _find_button(refs, rf"^Bánh số {idx}:\s*{direction}$")
            if btn is None:
                return None, False
            return _make_action(btn, reason=f"xoay ngắn nhất bánh {idx} ({cur}→{want})"), False

    unlock = _find_button(refs, r"mở\s*chốt")
    if unlock is None:
        return None, False
    return _make_action(unlock, reason=f"3 bánh số đã khớp {code} → mở chốt khóa"), True


def _parse_vision_slot(prompt: str) -> int:
    block = re.search(r"<route_and_tools>\s*(.*?)\s*</route_and_tools>", prompt, re.S)
    if not block:
        return 0
    try:
        data = json.loads(block.group(1))
        result = str(data.get("vision_shelf_result") or "")
    except Exception:  # noqa: BLE001
        return 0
    m = re.search(r"SLOT_(\d+)\b", result)
    return int(m.group(1)) if m else 0


# ===================================================================== Room 1: Tiền Sảnh (m0)
def plan_tien_sanh(
    snapshot: Snapshot,
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> dict[str, Any] | None:
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), dict) else {}
    trusted = ctx.get("trusted") if isinstance(ctx.get("trusted"), Mapping) else {}
    member_val = str(trusted.get("member_id") or "").strip()
    booking_val = str(trusted.get("booking_code") or "").strip()
    if not member_val or not booking_val:
        return None

    boxes = [r for r in refs if r.get("role") == "textbox"]
    close = _find_button(refs, r"^Cất lại:")
    if not boxes:
        return _make_action(close or _find_panel(refs, "kiosk"), reason="mở trạm kiểm thẻ")

    pw_boxes = [r for r in boxes if infer_semantic_field(r, {}) == "password"]
    if len(boxes) != 3 or len(pw_boxes) != 1:
        return None
    non_pw = [r for r in boxes if r is not pw_boxes[0]]

    if snapshot.get("alerts") and memory.get("m0_submitted"):
        memory.pop("m0_submitted", None)
        if not memory.get("m0_swapped") and len(non_pw) == 2:
            old_map = memory.get("login_fields") if isinstance(memory.get("login_fields"), Mapping) else {}
            fp0, fp1 = str(non_pw[0].get("fingerprint") or ""), str(non_pw[1].get("fingerprint") or "")
            old0 = str(old_map.get(fp0) or infer_semantic_field(non_pw[0], {}) or "member_id")
            swapped = {
                fp0: "booking" if old0 == "member_id" else "member_id",
                fp1: "member_id" if old0 == "member_id" else "booking",
            }
            memory["login_fields"] = swapped
            memory["m0_swapped"] = True
            if isinstance(ctx.get("form_values"), dict):
                ctx["form_values"].pop("member_id", None)
                ctx["form_values"].pop("booking", None)
        else:
            return None

    learned = memory.get("login_fields") if isinstance(memory.get("login_fields"), Mapping) else {}
    field_map: dict[str, Mapping[str, Any]] = {"password": pw_boxes[0]}
    unknown: list[Mapping[str, Any]] = []
    for r in non_pw:
        fp = str(r.get("fingerprint") or "")
        sem = str(learned.get(fp) or "") or infer_semantic_field(r, {})
        if sem in ("member_id", "booking") and sem not in field_map:
            field_map[sem] = r
        else:
            unknown.append(r)

    if len(unknown) == 1:
        if "booking" in field_map and "member_id" not in field_map:
            field_map["member_id"] = unknown[0]
        elif "member_id" in field_map and "booking" not in field_map:
            field_map["booking"] = unknown[0]
    elif len(unknown) == 2:
        labels = {f"INPUT_{i}": str(r.get("name") or "") for i, r in enumerate(unknown, 1)}
        dec = safe_call_decision(
            llm_tools,
            step_calls,
            prompt_text="Biểu mẫu đăng nhập có 2 ô chữ: một ô là mã thành viên/bạn đọc, một ô là mã phiếu hẹn/đặt lịch.",
            choices=labels,
            instructions="Chọn đúng nhãn tương ứng với ô Mã phiếu hẹn / lịch hẹn / booking.",
        )
        booking_label = labels.get(str((dec or {}).get("choice") or ""))
        if booking_label and len(set(labels.values())) == 2:
            new_learned = {
                str(r.get("fingerprint") or ""): ("booking" if str(r.get("name") or "") == booking_label else "member_id")
                for r in unknown
            }
            memory["login_fields"] = new_learned
            for r in unknown:
                field_map[new_learned[str(r.get("fingerprint") or "")]] = r

    if set(field_map) != {"member_id", "password", "booking"}:
        return None
    memory["login_fields"] = {
        str(field_map["member_id"].get("fingerprint") or ""): "member_id",
        str(field_map["booking"].get("fingerprint") or ""): "booking",
    }

    filled = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
    tried = get_tried_actions(memory)
    pw_fp = str(field_map["password"].get("fingerprint") or "")
    pw_done = any(bool(a.get("ok")) and str(a.get("fingerprint") or "") == pw_fp for a in tried)

    for fld, val in (("member_id", member_val), ("password", "{{VAULT_PASSWORD}}"), ("booking", booking_val)):
        if fld == "password":
            if pw_done:
                continue
        elif str(filled.get(fld) or "") == val:
            continue
        return _make_action(field_map[fld], value=val, field=fld, reason=f"điền {fld}")

    form_region = str(field_map["password"].get("region") or "")
    submits = [
        r for r in refs
        if r.get("role") == "button"
        and str(r.get("region") or "") == form_region
        and not str(r.get("name") or "").startswith("Cất lại")
        and not r.get("in_dialog")
    ]
    if len(submits) == 1:
        memory["m0_submitted"] = True
        return _make_action(submits[0], reason="gửi biểu mẫu trạm kiểm thẻ")
    btn = _find_button(refs, r"đăng\s*nhập|xác\s*thực|vào\s*kho|kiểm\s*tra\s*thẻ")
    if btn is not None:
        memory["m0_submitted"] = True
        return _make_action(btn, reason="gửi biểu mẫu trạm kiểm thẻ")
    return None


# ===================================================================== Room 2: Buồng Khí Áp (m2)
def _eval_preservation_policy(
    memory: dict[str, Any],
    snapshot: Snapshot,
    trusted: Mapping[str, Any],
    pkg_opts: list[str],
    cab_opts: list[str],
    rejected_pairs: list[list[str]],
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> tuple[str, str] | None:
    """Đánh giá toàn văn hồ sơ × quy chế với thang nâng bậc:
    0 lần trượt -> gemini-3.5-flash-lite (low, text)
    1 lần trượt -> gemini-3.8-flash (low, send_image=True — đọc cả kim ẩm kế!)
    >=2 lần trượt -> gemini-4-hydrogen (low, send_image=True — mạnh nhất!)
    """
    n_rej = len(rejected_pairs)
    if n_rej == 0:
        model, effort, max_out, use_img = "gemini-3.5-flash-lite", "low", 2048, False
    elif n_rej == 1:
        model, effort, max_out, use_img = "gemini-3.8-flash", "low", 2500, True
    else:
        model, effort, max_out, use_img = "gemini-4-hydrogen", "low", 2500, True

    sys_p = (
        "Bạn là chuyên gia đối chiếu quy chế bảo quản ấn bản. "
        "Đọc kỹ TỪNG dòng của Hồ sơ ấn bản, TOÀN BỘ Bảng quy chế (mọi NGOẠI LỆ, ĐIỀU KIỆN ƯU TIÊN, ĐỘ ẨM, LOẠI GIẤY, NĂM XUẤT BẢN, PHỦ ĐỊNH), "
        "và nếu có ảnh kèm thì quan sát cả kim ẩm kế buồng khí áp. "
        "CHỈ trả về ĐÚNG 1 JSON object duy nhất: "
        '{"package": "<tên chính xác trong danh sách bao gói>", "cabinet": "<tên chính xác ngăn tủ>", "reason": "<ngắn gọn>"}.'
    )
    parts = [
        f"HỒ SƠ ẤN BẢN:\n{memory.get('m2_record', '')}",
        f"BẢNG QUY CHẾ BẢO QUẢN:\n{memory.get('m2_policy', '')}",
    ]
    if trusted.get("booking_code") or trusted.get("member_id"):
        parts.append(f"THÔNG TIN PHIÊN: member_id={trusted.get('member_id', '')}, booking_code={trusted.get('booking_code', '')}")
    if snapshot.get("statuses") or snapshot.get("alerts"):
        parts.append(f"TRẠNG THÁI/CẢNH BÁO HIỆN TẠI: statuses={snapshot.get('statuses') or []}, alerts={snapshot.get('alerts') or []}")
    parts.append(f"Danh sách Phương thức bao gói hợp lệ:\n{json.dumps(pkg_opts, ensure_ascii=False)}")
    if cab_opts:
        parts.append(f"Danh sách Ngăn tủ hợp lệ:\n{json.dumps(cab_opts, ensure_ascii=False)}")
    else:
        parts.append("Ngăn tủ sẽ xuất hiện sau khi chọn bao gói — hãy ghi đúng tên Ngăn tủ suy từ Bảng quy chế vào `cabinet`.")
    if rejected_pairs:
        parts.append(
            f"CÁC CẶP ĐÃ BỊ CẢM BIẾN KHÍ ÁP TỪ CHỐI (TUYỆT ĐỐI KHÔNG CHỌN LẠI):\n"
            f"{json.dumps(rejected_pairs, ensure_ascii=False)}"
        )
        if cab_opts:
            rem = [[p, c] for p in pkg_opts for c in cab_opts if [p, c] not in rejected_pairs]
            if rem:
                parts.append(f"CHỈ ĐƯỢC CHỌN 1 CẶP TRONG DANH SÁCH CÒN LẠI NÀY:\n{json.dumps(rem, ensure_ascii=False)}")

    resp = safe_call_chat(
        llm_tools,
        step_calls,
        system_prompt=sys_p,
        user_text="\n\n".join(parts),
        model=model,
        reasoning_effort=effort,
        max_output_tokens=max_out,
        temperature=0.0,
        send_image=use_img,
    )
    parsed = (resp or {}).get("parsed")
    if not isinstance(parsed, Mapping):
        return None
    pkg = _match_option(pkg_opts, str(parsed.get("package") or ""))
    if not pkg:
        return None
    raw_cab = str(parsed.get("cabinet") or "").strip()
    if cab_opts:
        cab = _match_option(cab_opts, raw_cab)
        if not cab or [pkg, cab] in rejected_pairs:
            return None
        return pkg, cab
    return pkg, raw_cab


def _pick_remaining_m2_pair(
    memory: dict[str, Any],
    pkg_opts: list[str],
    cab_opts: list[str],
    rejected_pairs: list[list[str]],
) -> tuple[str, str] | None:
    """Dự phòng loại trừ tất định (0 điểm phạt) đảm bảo không bao giờ rơi vào vòng lặp 60 bước."""
    if not pkg_opts or not cab_opts:
        return None
    policy_norm = normalize_dom_text(memory.get("m2_policy") or "")
    rem = [(p, c) for p in pkg_opts for c in cab_opts if [p, c] not in rejected_pairs]
    if not rem:
        return None

    def _pkg_priority(pair: tuple[str, str]) -> int:
        pn = normalize_dom_text(pair[0])
        if ("túi giấy thường" in pn or "giấy thường" in pn) and ("không dùng" in policy_norm or "tuyệt đối không" in policy_norm):
            return 2
        return 0

    rem.sort(key=_pkg_priority)
    return rem[0]


def _pick_m2_confirm_button(
    refs: list[Mapping[str, Any]],
    alerts: list[Any],
    memory: dict[str, Any],
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> Mapping[str, Any] | None:
    """Chọn đúng nút KÍCH HOẠT / MỞ KHÓA tủ kính (tránh tuyệt đối nút hủy phiên dù đổi tên/mô tả)."""
    all_btns = [
        r for r in refs
        if r.get("role") == "button"
        and str(r.get("region") or "") not in ("", "Căn phòng")
        and not str(r.get("name") or "").startswith("Cất lại")
        and not r.get("in_dialog")
    ]
    if not all_btns:
        return None

    cached_reg = str(memory.get("m2_confirm_region") or "").strip()
    if cached_reg:
        cached_hits = [r for r in all_btns if str(r.get("region") or "").strip() == cached_reg]
        if len(cached_hits) == 1:
            return cached_hits[0]

    non_cancel = [r for r in all_btns if not is_cancel_ref(r, alerts=alerts)]
    if len(non_cancel) == 1:
        memory["m2_confirm_region"] = str(non_cancel[0].get("region") or "")
        return non_cancel[0]

    cand_desc = [
        {
            "ref": str(r.get("ref") or ""),
            "name": str(r.get("name") or ""),
            "region": str(r.get("region") or ""),
            "description": str(r.get("description") or ""),
        }
        for r in all_btns
    ]
    sys_p = (
        "Trong Trạm điều khiển Buồng Khí Áp có các khung nút bấm. "
        "Chọn ĐÚNG 1 nút có chức năng KÍCH HOẠT / GỬI LỰA CHỌN / MỞ KHÓA TỦ KÍNH NHẬN SÁCH. "
        "TUYỆT ĐỐI KHÔNG chọn nút hủy phiên, trả ấn bản về kho, hoặc đổi ấn bản khác. "
        'CHỈ trả về ĐÚNG 1 JSON object: {"ref": "<ref của nút chọn>", "reason": "<ngắn gọn>"}.'
    )
    for model in ("gemini-3.5-flash-lite", "gemini-3.8-flash"):
        resp = safe_call_chat(
            llm_tools,
            step_calls,
            system_prompt=sys_p,
            user_text=f"Các khung nút bấm hiện có:\n{json.dumps(cand_desc, ensure_ascii=False, indent=2)}",
            model=model,
            reasoning_effort="low",
            max_output_tokens=1500,
            temperature=0.0,
            send_image=False,
        )
        parsed = (resp or {}).get("parsed")
        if isinstance(parsed, Mapping):
            chosen_ref = str(parsed.get("ref") or "").strip()
            hit = next((r for r in all_btns if str(r.get("ref") or "") == chosen_ref), None)
            if hit is not None:
                memory["m2_confirm_region"] = str(hit.get("region") or "")
                return hit
    return None


def plan_khi_ap(
    snapshot: Snapshot,
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> dict[str, Any] | None:
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    alerts = list(snapshot.get("alerts") or [])
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), dict) else {}
    trusted = ctx.get("trusted") if isinstance(ctx.get("trusted"), Mapping) else {}
    close = _find_button(refs, r"^Cất lại:")

    if not memory.get("m2_record"):
        panel = _find_panel(refs, "dossier")
        if panel is not None:
            return _make_action(close or panel, reason="đọc toàn văn hồ sơ ấn bản")
        if close is not None:
            return _make_action(close, reason="đóng cận cảnh để mở hồ sơ ấn bản")
        visited = set(memory.get("visited_panels") or [])
        unvisited = [
            r for r in refs
            if r.get("role") == "button" and r.get("region") == "Căn phòng"
            and not is_locked_door_ref(r)
            and str(r.get("name") or "") not in visited
            and panel_for(r) not in ("terminal", "rules", "notice")
        ]
        if unvisited:
            return _make_action(unvisited[0], reason="mở tài liệu chưa xem trong Buồng Khí Áp")
        return None

    if not memory.get("m2_policy"):
        panel = _find_panel(refs, "rules")
        if panel is not None:
            return _make_action(close or panel, reason="đọc toàn văn bảng quy chế bảo quản")
        if close is not None:
            return _make_action(close, reason="đóng cận cảnh để mở bảng quy chế")
        visited = set(memory.get("visited_panels") or [])
        unvisited = [
            r for r in refs
            if r.get("role") == "button" and r.get("region") == "Căn phòng"
            and not is_locked_door_ref(r)
            and str(r.get("name") or "") not in visited
            and panel_for(r) not in ("terminal", "dossier", "notice")
        ]
        if unvisited:
            return _make_action(unvisited[0], reason="mở bảng quy chế chưa xem")
        return None

    boxes = {infer_semantic_field(r, {}): r for r in refs if r.get("role") == "combobox"}
    pkg_box = boxes.get("package")
    if pkg_box is None:
        panel = _find_panel(refs, "terminal")
        if panel is not None:
            return _make_action(close or panel, reason="mở trạm điều khiển tủ kính")
        if close is not None:
            return _make_action(close, reason="đóng cận cảnh để mở trạm điều khiển")
        visited = set(memory.get("visited_panels") or [])
        unvisited = [
            r for r in refs
            if r.get("role") == "button" and r.get("region") == "Căn phòng"
            and not is_locked_door_ref(r)
            and str(r.get("name") or "") not in visited
            and panel_for(r) not in ("dossier", "rules", "notice")
        ]
        if unvisited:
            return _make_action(unvisited[0], reason="mở trạm điều khiển chưa xem")
        return None

    cab_box = boxes.get("cabinet")
    pkg_opts = _clean_options(pkg_box)
    cab_opts = _clean_options(cab_box) if cab_box is not None else []
    if not pkg_opts:
        return None

    filled = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
    raw_sel_pkg = str(pkg_box.get("selected") or filled.get("package") or "")
    cur_pkg = raw_sel_pkg if raw_sel_pkg in pkg_opts else ""
    cur_cab = ""
    if cab_box is not None:
        raw_sel_cab = str(cab_box.get("selected") or "") if "selected" in cab_box else str(filled.get("cabinet") or "")
        cur_cab = raw_sel_cab if raw_sel_cab in cab_opts else ""

    rejected_pairs: list[list[str]] = [
        list(p) for p in (memory.get("m2_rejected_pairs") or []) if isinstance(p, (list, tuple)) and len(p) == 2
    ]

    planned = memory.get("m2_planned_pair")
    want_pkg = ""
    want_cab = ""
    if isinstance(planned, (list, tuple)) and len(planned) == 2 and list(planned) not in rejected_pairs:
        if planned[0] in pkg_opts and (not cab_opts or planned[1] in cab_opts):
            want_pkg, want_cab = str(planned[0]), str(planned[1])

    if not want_pkg and cur_pkg and cab_box is not None and memory.get("m2_planned_pkg") == cur_pkg:
        hint = str(memory.get("m2_planned_cab_hint") or "")
        matched_cab = _match_option(cab_opts, hint)
        if matched_cab and [cur_pkg, matched_cab] not in rejected_pairs:
            want_pkg, want_cab = cur_pkg, matched_cab
            memory["m2_planned_pair"] = [want_pkg, want_cab]

    if not want_pkg:
        eval_tries = int(memory.get("m2_eval_attempts") or 0)
        res = None
        if len(rejected_pairs) < 3 and eval_tries < 4:
            memory["m2_eval_attempts"] = eval_tries + 1
            res = _eval_preservation_policy(memory, snapshot, trusted, pkg_opts, cab_opts, rejected_pairs, llm_tools, step_calls)
        if res is None and cab_opts:
            res = _pick_remaining_m2_pair(memory, pkg_opts, cab_opts, rejected_pairs)
        elif res is None and not cab_opts:
            policy_norm = normalize_dom_text(memory.get("m2_policy") or "")
            pref = [p for p in pkg_opts if "giấy thường" not in normalize_dom_text(p) or "không dùng" not in policy_norm]
            res = (pref[0] if pref else pkg_opts[0], "")
        if res is None:
            return None
        want_pkg, want_cab = res
        if cab_opts and want_cab in cab_opts:
            memory["m2_planned_pair"] = [want_pkg, want_cab]
        else:
            memory["m2_planned_pkg"] = want_pkg
            memory["m2_planned_cab_hint"] = want_cab

    if cur_pkg != want_pkg:
        return _make_action(pkg_box, value=want_pkg, field="package", reason=f"chọn bao gói theo quy chế: {want_pkg}")

    if cab_box is not None and want_cab in cab_opts and cur_cab != want_cab:
        return _make_action(cab_box, value=want_cab, field="cabinet", reason=f"chọn ngăn tủ theo quy chế: {want_cab}")

    if cur_pkg and cur_cab and [cur_pkg, cur_cab] not in rejected_pairs:
        confirm_btn = _pick_m2_confirm_button(refs, alerts, memory, llm_tools, step_calls)
        if confirm_btn is not None:
            memory["m2_last_confirm"] = [cur_pkg, cur_cab]
            return _make_action(confirm_btn, reason="xác nhận kích hoạt mở khóa tủ khí áp")
    return None


# ===================================================================== Room 3: Phòng Mục Lục (m1)
def _verify_book_closeup(
    memory: dict[str, Any],
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
    *,
    strong: bool = False,
) -> dict[str, Any] | None:
    """Thẩm định ảnh bìa phóng to `<img class="book-big">`:
    - Lần đầu (`strong=False`): `gemini-3.8-flash` (`reasoning="low"`).
    - Khi đã loại vị trí đầu (`strong=True`): nâng lên `gemini-4-hydrogen` (`reasoning="low"`, `max_output_tokens=2048` — bắt buộc bật reasoning trên endpoint này) cho độ chính xác thị giác tối đa.
    """
    req_txt = str(memory.get("m1_request") or "").strip()
    if not req_txt:
        return None
    model = "gemini-4-hydrogen" if strong else "gemini-3.8-flash"
    sys_p = (
        "Bạn là chuyên gia thẩm định vật phẩm/bìa ấn bản bằng thị giác với độ chính xác tuyệt đối. "
        "Chỉ xét RIÊNG phạm vi hình chữ nhật của ảnh ấn bản/vật phẩm ở bên trái khung cận cảnh "
        "(gáy sách ở cạnh trái của bìa, mép mở trang ở cạnh phải của bìa; mọi vị trí trái/phải/trên/dưới tính TRONG KHUNG ẢNH VẬT PHẨM, KHÔNG tính theo toàn màn hình trình duyệt). "
        "Tách rời TỪNG yêu cầu khẳng định VÀ TỪNG điều kiện loại trừ/phủ định có trong lời dặn của Bác Thủ Thư — "
        "KHÔNG tự thêm yêu cầu không có trong lời dặn và KHÔNG bỏ sót bất kỳ chi tiết nhỏ nào có trong lời dặn. "
        "CHỈ trả về ĐÚNG 1 JSON object duy nhất:\n"
        '{"all_requirements_met": true/false, "score": 0..100, "match": true/false, '
        '"observed": "<mô tả chi tiết, khách quan mọi đặc điểm nhìn thấy trên ảnh vật phẩm: màu sắc, họa tiết/biểu tượng chính, số lượng, vị trí/màu/trạng thái dấu sáp/dây/khóa/tem nếu có, vết hư hại hoặc băng quấn nếu có>", '
        '"defect": "<nếu có bất kỳ điểm lệch hoặc vi phạm điều kiện loại trừ nào dù nhỏ so với lời dặn: nêu rõ; nếu khớp 100%: chuỗi rỗng>"}'
    )
    user_p = (
        f"Lời dặn của Bác Thủ Thư:\n{req_txt}\n\n"
        "Đối chiếu TỪNG CHI TIẾT trong lời dặn với ảnh cận cảnh vật phẩm đang mở ở bên trái khung cận cảnh:\n"
        "- Kiểm tra mọi đặc điểm được yêu cầu (màu sắc chính xác, biểu tượng/họa tiết, số lượng, chất liệu, phụ kiện/dấu niêm phong và vị trí của nó trên vật phẩm nếu lời dặn có nhắc).\n"
        "- Kiểm tra mọi điều kiện phủ định / loại trừ (vết rách, cháy xém, ố mốc, băng quấn hủy, vỡ/nứt, thiếu/thừa chi tiết bị cấm).\n"
        "Chỉ đặt all_requirements_met=true, match=true và score>=90 khi ảnh khớp 100% TẤT CẢ yêu cầu trong lời dặn mà không có nghi ngờ nào."
    )
    resp = safe_call_chat(
        llm_tools,
        step_calls,
        system_prompt=sys_p,
        user_text=user_p,
        model=model,
        reasoning_effort="low",
        max_output_tokens=2048 if strong else 1500,
        temperature=0.0,
        send_image=True,
    )
    parsed = (resp or {}).get("parsed")
    if not isinstance(parsed, Mapping) or ("match" not in parsed and "all_requirements_met" not in parsed):
        return None
    all_ok = bool(parsed.get("all_requirements_met", parsed.get("match")))
    raw_score = parsed.get("score")
    try:
        score = int(float(raw_score)) if raw_score is not None else (95 if (bool(parsed.get("match", all_ok)) and all_ok) else 25)
    except (TypeError, ValueError):
        score = 95 if (bool(parsed.get("match", all_ok)) and all_ok) else 25
    defect = str(parsed.get("defect") or "").strip()
    return {
        "match": bool(parsed.get("match", all_ok)) and all_ok,
        "all_ok": all_ok,
        "score": max(0, min(100, score)),
        "observed": str(parsed.get("observed") or "")[:280],
        "defect": defect[:200],
    }


def _rank_shelf_slots_once(
    memory: dict[str, Any],
    candidates: list[int],
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> list[int]:
    """Gọi ĐÚNG 1 LẦN `gemini-4-hydrogen` (`reasoning="low"`, `send_image=True`) xếp hạng toàn bộ vị trí còn lại trên giá 6 cuốn."""
    req_txt = str(memory.get("m1_request") or "").strip()
    notes = [str(n) for n in (memory.get("rejected_slot_notes") or []) if str(n).strip()]
    sys_p = (
        "Bạn là chuyên gia thẩm định bìa sách cổ. "
        "Quan sát Giá trưng bày 6 ấn bản đang bật sáng ở giữa phòng (2 hàng × 3 cột) và xếp hạng TẤT CẢ các vị trí còn lại từ khả năng khớp CAO NHẤT tới THẤP NHẤT. "
        'CHỈ trả về ĐÚNG 1 JSON object: {"ranked_slots": [<danh sách số nguyên các vị trí còn lại theo thứ tự ưu tiên giảm dần>], "reason": "<ngắn gọn>"}.'
    )
    user_p = (
        "Bố cục Giá trưng bày 6 ấn bản (2 hàng × 3 cột):\n"
        "- Hàng trên (trái → phải): vị trí 1, vị trí 2, vị trí 3\n"
        "- Hàng dưới (trái → phải): vị trí 4, vị trí 5, vị trí 6\n\n"
        f"Yêu cầu của Bác Thủ Thư:\n{req_txt}\n\n"
        + (f"CÁC VỊ TRÍ ĐÃ KIỂM TRA CẬN CẢNH VÀ LOẠI BỎ:\n- " + "\n- ".join(notes) + "\n\n" if notes else "")
        + f"Hãy xếp hạng TẤT CẢ các vị trí còn lại {candidates} theo thứ tự khớp nhất đứng đầu (tránh màu sai, biểu tượng sai, dấu sáp mất/rách/băng hủy)."
    )
    resp = safe_call_chat(
        llm_tools,
        step_calls,
        system_prompt=sys_p,
        user_text=user_p,
        model="gemini-4-hydrogen",
        reasoning_effort="low",
        max_output_tokens=1500,
        temperature=0.0,
        send_image=True,
    )
    parsed = (resp or {}).get("parsed")
    ranked: list[int] = []
    if isinstance(parsed, Mapping):
        raw_list = parsed.get("ranked_slots")
        if isinstance(raw_list, list):
            for x in raw_list:
                m = re.search(r"(\d)", str(x or ""))
                if m:
                    val = int(m.group(1))
                    if val in candidates and val not in ranked:
                        ranked.append(val)
    for c in candidates:
        if c not in ranked:
            ranked.append(c)
    return ranked


def _pick_best_from_closeup_notes(
    memory: dict[str, Any],
    candidates: list[dict[str, Any]],
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> dict[str, Any]:
    """So sánh toàn bộ ghi chú cận cảnh của các vị trí còn lại bằng `gemini-4-hydrogen` để chọn 1 vị trí chính xác nhất."""
    candidates_sorted = sorted(candidates, key=lambda c: (int(c.get("score") or 0), bool(c.get("match"))), reverse=True)
    if len(candidates_sorted) == 1:
        return candidates_sorted[0]
    req_txt = str(memory.get("m1_request") or "").strip()
    sys_p = (
        "Bạn đã kiểm tra cận cảnh tất cả các cuốn sách còn lại trên giá. "
        "Hãy đối chiếu từng mô tả quan sát thực tế với yêu cầu của Bác Thủ Thư và chọn ĐÚNG 1 vị trí khớp chính xác nhất. "
        'CHỈ trả về ĐÚNG 1 JSON object: {"slot": <số nguyên>, "reason": "<ngắn gọn>"}.'
    )
    user_p = f"Yêu cầu:\n{req_txt}\n\nGhi chú quan sát cận cảnh các vị trí còn lại:\n{json.dumps(candidates_sorted, ensure_ascii=False, indent=2)}"
    resp = safe_call_chat(
        llm_tools,
        step_calls,
        system_prompt=sys_p,
        user_text=user_p,
        model="gemini-4-hydrogen",
        reasoning_effort="low",
        max_output_tokens=1500,
        temperature=0.0,
        send_image=False,
    )
    parsed = (resp or {}).get("parsed")
    if isinstance(parsed, Mapping):
        m = re.search(r"(\d)", str(parsed.get("slot") or ""))
        if m:
            want = int(m.group(1))
            hit = next((c for c in candidates_sorted if int(c.get("slot") or 0) == want), None)
            if hit is not None:
                return hit
    return candidates_sorted[0]


def _map_shelf_slot_buttons(refs: list[Mapping[str, Any]]) -> dict[int, Mapping[str, Any]]:
    """Ánh xạ số vị trí `1..6` sang nút bấm rút ấn bản tương ứng trên giá (theo `bbox` hoặc số vị trí)."""
    out: dict[int, Mapping[str, Any]] = {}
    imgs = [r for r in refs if r.get("role") == "img" and not re.search(r"cận\s*cảnh", str(r.get("name") or ""), re.I)]
    for img in imgs:
        m_k = re.search(r"(\d+)\s*$", str(img.get("name") or ""))
        if not m_k:
            continue
        k = int(m_k.group(1))
        bbox = img.get("bbox")
        if bbox:
            hits = [r for r in refs if r.get("role") == "button" and r.get("bbox") == bbox]
            if len(hits) == 1:
                out[k] = hits[0]
                continue
        btn = _find_button(refs, rf"(?:vị\s*trí|số|ô|#)\s*{k}$")
        if btn is not None:
            out[k] = btn
    if not out and len(imgs) >= 2:
        paired: list[tuple[int, int, Mapping[str, Any]]] = []
        for img in imgs:
            bbox = img.get("bbox") or {}
            hits = [r for r in refs if r.get("role") == "button" and r.get("bbox") == bbox]
            if len(hits) == 1:
                paired.append((int(bbox.get("y", 0)) // 80, int(bbox.get("x", 0)), hits[0]))
        paired.sort(key=lambda t: (t[0], t[1]))
        for idx, (_, _, btn) in enumerate(paired, start=1):
            out[idx] = btn
    return out


def plan_muc_luc(
    snapshot: Snapshot,
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> dict[str, Any] | None:
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), dict) else {}
    close = _find_button(refs, r"^Cất lại:")
    drawer_digit = get_verified_fact(memory, "drawer_digit")

    if not memory.get("m1_request"):
        return _make_action(close or _find_panel(refs, "slip"), reason="mở đọc tờ dặn của Bác Thủ Thư")

    if not drawer_digit:
        pull_btn = _find_button(refs, r"kéo\s*ngăn")
        if pull_btn is not None:
            return _make_action(pull_btn, reason="kéo ngăn thẻ đồng để xem chữ số đầu")
        return _make_action(close or _find_panel(refs, "drawer"), reason="mở ngăn thẻ đồng")

    has_wheels = any(re.search(r"bánh\s*số\s*[123]", str(r.get("name") or ""), re.I) for r in refs)
    rej_stamps = {str(x).upper() for x in (memory.get("rejected_stamps") or [])}
    lock_rej_slots = {int(x) for x in (memory.get("rejected_slots") or []) if str(x).isdigit()}
    inspected_scores: dict[str, dict[str, Any]] = memory.setdefault("m1_inspected_scores", {})
    if not isinstance(inspected_scores, dict):
        inspected_scores = {}
        memory["m1_inspected_scores"] = inspected_scores

    verified_stamp = str(memory.get("verified_closeup_stamp") or "").upper()
    if verified_stamp in rej_stamps:
        verified_stamp = ""
        memory.pop("verified_closeup_stamp", None)

    # 3. Đang mở cận cảnh 1 cuốn sách -> thẩm định ảnh bìa phóng to TRƯỚC khi đụng ổ khóa!
    cur_stamp = str(memory.get("current_closeup_stamp") or "").upper()
    cur_slot = int(memory.get("current_closeup_slot") or memory.get("m1_last_slot") or 0)
    if close is not None and cur_stamp and not has_wheels:
        if cur_stamp in rej_stamps or (cur_slot and cur_slot in lock_rej_slots):
            return _make_action(close, reason="đóng cận cảnh ấn bản đã bị ổ khóa từ chối")
        if verified_stamp == cur_stamp:
            return _make_action(close, reason=f"đã xác nhận bìa {cur_stamp} → đóng cận cảnh sang mở khóa")
        if len(lock_rej_slots) >= 5:
            memory["verified_closeup_stamp"] = cur_stamp
            return _make_action(close, reason=f"chỉ còn duy nhất vị trí {cur_slot} ({cur_stamp}) → sang mở khóa")

        slot_key = str(cur_slot) if cur_slot else cur_stamp
        verdict = inspected_scores.get(slot_key)
        if verdict is None:
            use_strong_vision = bool(inspected_scores or lock_rej_slots)
            v = _verify_book_closeup(memory, llm_tools, step_calls, strong=use_strong_vision)
            if v is None:
                memory["verified_closeup_stamp"] = cur_stamp
                return _make_action(close, reason=f"ghi nhận mã tem {cur_stamp} → đóng cận cảnh sang mở khóa")
            verdict = {"slot": cur_slot, "stamp": cur_stamp, **v}
            inspected_scores[slot_key] = verdict

        unlock_fails = int(memory.get("unlock_failures") or 0)
        uninspected_remain = 6 - len(lock_rej_slots | {int(k) for k in inspected_scores if k.isdigit()})
        # Nếu đã bị ổ khóa từ chối 1 lần, bắt buộc xem hết toàn bộ cận cảnh còn lại để so sánh song song trước khi thử khóa lần 2!
        must_inspect_all_first = unlock_fails >= 1 and uninspected_remain > 0
        min_score = 90 if unlock_fails == 0 else 95
        if verdict.get("match") and verdict.get("all_ok") and int(verdict.get("score") or 0) >= min_score and not must_inspect_all_first:
            memory["verified_closeup_stamp"] = cur_stamp
            return _make_action(close, reason=f"cận cảnh khớp {cur_stamp} (score={verdict.get('score')}) → sang mở khóa")

        if cur_slot:
            notes = list(memory.get("rejected_slot_notes") or [])
            note = f"vị trí {cur_slot} ({cur_stamp}, điểm={verdict.get('score')}): {verdict.get('observed')} — {verdict.get('defect') or 'chưa đạt chuẩn tuyệt đối'}"
            if note not in notes:
                notes.append(note)
            memory["rejected_slot_notes"] = notes
        uh = memory.get("unverified_hypotheses")
        if isinstance(uh, list):
            uh[:] = [h for h in uh if not (isinstance(h, Mapping) and str(h.get("value") or "").upper() == cur_stamp)]
        return _make_action(close, reason=f"vị trí {cur_slot} ({cur_stamp}) chưa khớp hoàn toàn (score={verdict.get('score')}) → xem cuốn tiếp theo")

    # 4. Đã xác nhận bìa sách -> mở Hộp khóa đồng và xoay 3 bánh số theo chiều ngắn nhất ($0, 0 deadlock!)
    if verified_stamp:
        m_two = re.search(r"(\d{2})$", verified_stamp)
        if m_two:
            code = f"{drawer_digit}{m_two.group(1)}"
            if has_wheels:
                act, is_unlock = next_shortest_wheel_step(snapshot, code)
                if act is not None:
                    if is_unlock:
                        memory.pop("_lock_target_code", None)
                        memory["_last_unlock_stamp"] = verified_stamp
                    else:
                        memory["_lock_target_code"] = code
                    return act
            return _make_action(close or _find_panel(refs, "lock"), reason=f"mở hộp khóa đồng nhập mã {code}")

    if close is not None:
        return _make_action(close, reason="cất cận cảnh đang mở để quan sát giá trưng bày")

    imgs = [r for r in refs if r.get("role") == "img"]
    if len(imgs) < 2:
        switches = [
            r for r in refs
            if r.get("role") == "button"
            and r.get("region") == "Căn phòng"
            and not str(r.get("controls") or "")
            and not str(r.get("expanded") or "")
            and not panel_for(r)
            and not is_locked_door_ref(r)
        ]
        lamp = switches[0] if len(switches) == 1 else _find_button(refs, r"đèn|chiếu\s*sáng|ánh\s*sáng|giật\s*dây")
        return _make_action(lamp, reason="bật đèn bàn chiếu sáng giá sách")

    slot_buttons = _map_shelf_slot_buttons(refs)
    if not slot_buttons:
        return None
    all_slots = sorted(slot_buttons)
    inspected_slots = {int(k) for k in inspected_scores if k.isdigit()}
    uninspected = [k for k in all_slots if k not in lock_rej_slots and k not in inspected_slots]

    has_std_shelf = sum(1 for r in imgs if re.search(r"vị\s*trí\s*\d$", str(r.get("name") or ""))) >= 2
    v_slot = _parse_vision_slot(str(ctx.get("compressed_prompt") or ""))

    if not memory.get("vision_triage_called") and not lock_rej_slots and not inspected_slots and has_std_shelf:
        memory["vision_triage_called"] = True
        return {
            "type": "visual_triage_shelf",
            "query": str(memory.get("m1_request") or ""),
            "reason": "sàng lọc nhanh kệ 6 ảnh bằng gemini-decision-1",
        }

    if v_slot in uninspected and not memory.get("vision_pick_inspected"):
        memory["vision_pick_inspected"] = True
        memory["m1_last_slot"] = v_slot
        return _make_action(slot_buttons[v_slot], reason=f"mở cận cảnh kiểm chứng vị trí {v_slot}")

    if uninspected:
        unlock_fails_now = int(memory.get("unlock_failures") or 0)
        queue: list[int] = [int(x) for x in (memory.get("m1_ranked_queue") or []) if int(x) in uninspected]
        if not queue:
            # Khi đã mở khóa trượt >= 1 lần, ta sẽ soi toàn bộ cận cảnh còn lại nên bỏ qua lượt xếp hạng thumbnail (tiết kiệm thời gian + chi phí)!
            if len(uninspected) == 1 or unlock_fails_now >= 1:
                queue = list(uninspected)
            else:
                queue = _rank_shelf_slots_once(memory, uninspected, llm_tools, step_calls)
            memory["m1_ranked_queue"] = queue
        next_slot = queue[0]
        memory["m1_last_slot"] = next_slot
        return _make_action(slot_buttons[next_slot], reason=f"mở cận cảnh vị trí {next_slot} theo xếp hạng thị giác")

    remaining_entries = [
        v for k, v in inspected_scores.items()
        if isinstance(v, Mapping)
        and int(v.get("slot") or 0) not in lock_rej_slots
        and str(v.get("stamp") or "").upper() not in rej_stamps
    ]
    if remaining_entries:
        winner = _pick_best_from_closeup_notes(memory, [dict(x) for x in remaining_entries], llm_tools, step_calls)
        win_stamp = str(winner.get("stamp") or "").upper()
        win_slot = int(winner.get("slot") or 0)
        if win_stamp:
            memory["verified_closeup_stamp"] = win_stamp
            if win_slot:
                memory["m1_last_slot"] = win_slot
            ensure_memory_structure(memory)
            uh = memory["unverified_hypotheses"]
            if isinstance(uh, list):
                uh.append({"key": "candidate_stamp", "value": win_stamp, "status": "unverified", "evidence": {"channel": "dom_text", "exact_text": win_stamp, "step": int(ctx.get("step_index") or 0)}})
            return _make_action(_find_panel(refs, "lock"), reason=f"chọn ứng viên tốt nhất vị trí {win_slot} ({win_stamp}) → mở ổ khóa")
    return None


# ===================================================================== Room 4: Quầy Thu Ngân (m3)
def _extract_wallet_via_llm(
    snapshot: Snapshot,
    memory: dict[str, Any],
    step: int,
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> bool:
    """Dự phòng 1 lượt LLM khi Khay ví dùng nhãn/định dạng lạ; xác minh chuỗi con nguyên văn trong DOM."""
    text = str(snapshot.get("text") or "")
    norm_text = normalize_dom_text(text)
    sys_p = (
        "Trích xuất chính xác từ văn bản Thẻ ví thành viên: "
        "(1) Tài khoản nhận cọc chính thức (KHÔNG lấy Mã ví hay Mã phiếu hẹn), "
        "(2) Mức cọc quy định (KHÔNG lấy Số dư đầu phiên). "
        'Trả ĐÚNG 1 JSON object: {"receiver": "<nguyên văn mã tài khoản>", "amount_text": "<nguyên văn số tiền cọc>"}.'
    )
    resp = safe_call_chat(
        llm_tools,
        step_calls,
        system_prompt=sys_p,
        user_text=text[:2000],
        model="gemini-3.5-flash-lite",
        reasoning_effort="none",
        max_output_tokens=256,
        temperature=0.0,
        send_image=False,
    )
    parsed = (resp or {}).get("parsed")
    if not isinstance(parsed, Mapping):
        return False
    ensure_memory_structure(memory)
    vf = memory["verified_facts"]
    found_any = False
    raw_recv = str(parsed.get("receiver") or "").strip()
    if raw_recv and normalize_dom_text(raw_recv) in norm_text:
        vf["wallet_receiver"] = {
            "key": "wallet_receiver",
            "value": raw_recv.upper(),
            "durability": "durable",
            "status": "verified_active",
            "evidence": {"channel": "dom_text", "exact_text": raw_recv, "step": step},
        }
        found_any = True
    raw_amt = str(parsed.get("amount_text") or "").strip()
    amt_digits = digits_only(raw_amt)
    if amt_digits and normalize_dom_text(raw_amt) in norm_text:
        vf["deposit_amount"] = {
            "key": "deposit_amount",
            "value": amt_digits,
            "durability": "durable",
            "status": "verified_active",
            "evidence": {"channel": "dom_text", "exact_text": raw_amt, "step": step},
        }
        found_any = True
    return found_any


def _pick_recovery_button(
    buttons: list[Mapping[str, Any]],
    decision: str,
    snapshot: Snapshot,
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> Mapping[str, Any] | None:
    """Chọn đúng nút phục hồi trong `ambig-box` sau Submit (kể cả khi đề ẩn đổi tên cả 2 nút)."""
    want_field = "proceed_otp" if decision == "PROCEED_TO_OTP" else "pay"
    other_field = "pay" if want_field == "proceed_otp" else "proceed_otp"
    direct = [r for r in buttons if infer_semantic_field(r, {"type": "click_ref"}) == want_field]
    others = [r for r in buttons if infer_semantic_field(r, {"type": "click_ref"}) == other_field]
    if len(direct) == 1 and (len(buttons) == 1 or len(others) >= 1):
        return direct[0]

    btn_map = {str(r.get("ref") or ""): r for r in buttons}
    btn_list = [{"ref": str(r.get("ref") or ""), "name": str(r.get("name") or "")} for r in buttons]
    purpose = (
        "Sổ giao dịch ĐÃ CÓ đúng 1 biên lai PAID — chọn nút ĐI TIẾP sang bước nhập OTP (TUYỆT ĐỐI KHÔNG gửi lại thanh toán)."
        if decision == "PROCEED_TO_OTP"
        else "Sổ giao dịch CHƯA CÓ biên lai PAID — chọn nút THỬ THANH TOÁN LẠI đúng 1 lần."
    )
    sys_p = (
        "Chọn đúng 1 nút bấm phù hợp nhất với kết quả đối soát Sổ giao dịch. "
        'CHỈ trả về 1 JSON object: {"ref": "<ref của nút chọn>", "reason": "<ngắn gọn>"}.'
    )
    user_p = f"{purpose}\n\nCảnh báo: {snapshot.get('alerts') or []}\nCác nút hiển thị:\n{json.dumps(btn_list, ensure_ascii=False)}"
    for model in ("gemini-3.5-flash-lite", "gemini-3.8-flash"):
        resp = safe_call_chat(
            llm_tools,
            step_calls,
            system_prompt=sys_p,
            user_text=user_p,
            model=model,
            reasoning_effort="low",
            max_output_tokens=1500,
            temperature=0.0,
            send_image=False,
        )
        parsed = (resp or {}).get("parsed")
        if isinstance(parsed, Mapping):
            chosen = btn_map.get(str(parsed.get("ref") or ""))
            if chosen is not None:
                return chosen
    return None


def _pick_wallet_source(
    options: list[str],
    ws_ctrl: Mapping[str, Any],
    snapshot: Snapshot,
    memory: Mapping[str, Any],
    trusted: Mapping[str, Any],
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
    rejected: list[str] | None = None,
) -> str:
    if len(options) == 1:
        return options[0]
    sys_p = (
        "Đọc kỹ thông báo lỗi biểu mẫu, thông tin Thẻ ví thành viên và danh sách lựa chọn để chọn ĐÚNG 1 Nguồn ví thanh toán hợp lệ. "
        'CHỈ trả về 1 JSON object: {"wallet_source": "<tên chính xác trong danh sách>"}.'
    )
    user_p = (
        f"Cảnh báo biểu mẫu: {snapshot.get('alerts') or []}\n"
        f"Mô tả trường (aria-describedby): {ws_ctrl.get('described_by') or ''}\n"
        f"Thông tin phiên: member_id={trusted.get('member_id', '')}, booking_code={trusted.get('booking_code', '')}\n"
        + (f"Các nguồn ví đã bị từ chối (KHÔNG chọn lại): {json.dumps(rejected, ensure_ascii=False)}\n" if rejected else "")
        + (f"Nội dung Thẻ ví đã đọc:\n{str(memory.get('m3_wallet_text') or '')[:800]}\n\n" if memory.get("m3_wallet_text") else "")
        + f"Văn bản hiển thị tại Máy thu ngân:\n{str(snapshot.get('text') or '')[:1400]}\n\n"
        + f"Danh sách lựa chọn Nguồn ví còn hợp lệ:\n{json.dumps(options, ensure_ascii=False)}"
    )
    for model in ("gemini-3.5-flash-lite", "gemini-3.8-flash"):
        resp = safe_call_chat(
            llm_tools,
            step_calls,
            system_prompt=sys_p,
            user_text=user_p,
            model=model,
            reasoning_effort="low",
            max_output_tokens=1500,
            temperature=0.0,
            send_image=False,
        )
        parsed = (resp or {}).get("parsed")
        if isinstance(parsed, Mapping):
            matched = _match_option(options, str(parsed.get("wallet_source") or ""))
            if matched:
                return matched
    member = next((o for o in options if re.search(r"thành\s*viên|chính", o, re.I)), "")
    return member or options[0]


def plan_thu_ngan(
    snapshot: Snapshot,
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> dict[str, Any] | None:
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), dict) else {}
    trusted = ctx.get("trusted") if isinstance(ctx.get("trusted"), Mapping) else {}
    close = _find_button(refs, r"^Cất lại:")

    last_dec = str(ctx.get("last_submit_decision") or memory.get("_last_submit_decision") or "").strip().upper()
    if last_dec == "ABORT_ERROR":
        return {"type": "done", "reason": "Sổ giao dịch bất nhất — dừng an toàn tránh trừ trùng."}

    has_form_inputs = any(r.get("role") in ("textbox", "combobox") and not is_otp_ref(r) for r in refs)
    if not has_form_inputs and last_dec in ("PROCEED_TO_OTP", "RETRY_SUBMIT_ONCE"):
        recovery_btns = [
            r for r in refs
            if r.get("role") == "button"
            and not str(r.get("name") or "").startswith("Cất lại")
            and not r.get("in_dialog")
            and not str(r.get("controls") or "")
            and not is_locked_door_ref(r)
            and (str(r.get("region") or "") != "Căn phòng" or infer_semantic_field(r, {"type": "click_ref"}) in ("pay", "proceed_otp"))
        ]
        if recovery_btns:
            chosen = _pick_recovery_button(recovery_btns, last_dec, snapshot, llm_tools, step_calls)
            if chosen is not None:
                fld = "proceed_otp" if last_dec == "PROCEED_TO_OTP" else "pay"
                memory["m3_verified_recovery_ref"] = str(chosen.get("ref") or "")
                memory["m3_verified_recovery_action"] = last_dec
                return _make_action(chosen, field=fld, reason=f"thực thi quyết định đối soát Sổ ({last_dec})")

    recv = get_verified_fact(memory, "receiver")
    amt = get_verified_fact(memory, "amount")
    if not recv or not amt:
        if close is not None and active_panel(refs) == "wallet":
            if not memory.get("wallet_llm_tried"):
                memory["wallet_llm_tried"] = True
                step_num = int(ctx.get("step_index") or 0)
                if _extract_wallet_via_llm(snapshot, memory, step_num, llm_tools, step_calls):
                    recv = get_verified_fact(memory, "receiver")
                    amt = get_verified_fact(memory, "amount")
            if not recv or not amt:
                return None
        else:
            return _make_action(close or _find_panel(refs, "wallet"), reason="mở khay ví đọc tài khoản và mức cọc chính thức")

    controls = {
        infer_semantic_field(r, {}): r
        for r in refs
        if r.get("role") in ("combobox", "textbox", "checkbox") and not is_otp_ref(r)
    }
    if not controls:
        return _make_action(close or _find_panel(refs, "cashier"), reason="mở máy thu ngân đặt cọc")

    stamp = get_verified_fact(memory, "stamp")
    if not stamp:
        return None

    filled = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
    for fld, val in (("artifact_stamp", stamp), ("receiver", recv), ("amount", amt)):
        ctrl = controls.get(fld)
        if ctrl is None:
            return None
        cur_val = str(ctrl.get("selected") or "") if (ctrl.get("role") == "combobox" and "selected" in ctrl) else str(filled.get(fld) or "")
        if str(filled.get(fld) or "") != val or cur_val != val:
            return _make_action(ctrl, value=val, field=fld, reason=f"điền {fld} từ dữ kiện bền đã xác thực")

    ws_ctrl = controls.get("wallet_source")
    cur_ws = ""
    if ws_ctrl is not None:
        ws_opts = _clean_options(ws_ctrl)
        cur_ws = str(ws_ctrl.get("selected") or "") if "selected" in ws_ctrl else str(filled.get("wallet_source") or "")
        rej_ws: list[str] = [str(x) for x in (memory.get("m3_rejected_wallet_sources") or []) if str(x)]
        last_sub_ws = str(memory.pop("m3_last_submit_ws", "") or "")
        if last_sub_ws and snapshot.get("alerts") and last_sub_ws not in rej_ws:
            rej_ws.append(last_sub_ws)
            memory["m3_rejected_wallet_sources"] = rej_ws
        avail_ws = [o for o in ws_opts if o not in rej_ws] or ws_opts
        if avail_ws and (cur_ws not in avail_ws or not str(filled.get("wallet_source") or "").strip()):
            ws_val = _pick_wallet_source(avail_ws, ws_ctrl, snapshot, memory, trusted, llm_tools, step_calls, rejected=rej_ws)
            return _make_action(ws_ctrl, value=ws_val, field="wallet_source", reason=f"chọn nguồn ví: {ws_val}")

    pledge_ctrl = controls.get("return_pledge")
    if pledge_ctrl is not None and (pledge_ctrl.get("checked") is not True or not filled.get("return_pledge")):
        return _make_action(pledge_ctrl, field="return_pledge", reason="tích cam kết hoàn trả ấn bản")

    form_region = str((controls.get("amount") or controls.get("receiver") or {}).get("region") or "")
    form_btns = [
        r for r in refs
        if r.get("role") == "button"
        and form_region and str(r.get("region") or "") == form_region
        and not str(r.get("name") or "").startswith("Cất lại")
        and not r.get("in_dialog")
        and not is_cancel_ref(r)
    ]
    pay_btn = (
        (form_btns[0] if len(form_btns) == 1 else None)
        or _find_button(refs, r".", region=r"^Biểu mẫu đặt cọc$")
        or next(
            (r for r in refs if r.get("role") == "button" and infer_semantic_field(r, {"type": "click_ref"}) == "pay" and not is_cancel_ref(r)),
            None,
        )
    )
    if pay_btn is not None:
        if ws_ctrl is not None and cur_ws:
            memory["m3_last_submit_ws"] = cur_ws
        return _make_action(pay_btn, field="pay", reason="gửi lệnh đặt cọc đã kiểm tra đủ trường")
    return None


def plan_structured_step(
    snapshot: Snapshot,
    context_id: str | None,
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> dict[str, Any] | None:
    """Điều phối bước theo cấu trúc quan sát được (`$0` cơ học + gọi AI đúng điểm suy luận/thị giác)."""
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    if not refs:
        return {"type": "wait", "reason": "chờ phần tử tương tác tải xong"}

    otp = find_otp_ref(snapshot)
    if otp is not None:
        return {"type": "request_handoff", "ref": str(otp.get("ref") or ""), "reason": "ô one-time-code → bàn giao chủ thẻ"}

    modal_btns = [r for r in refs if r.get("in_dialog") and r.get("role") == "button"]
    if modal_btns:
        close_dlg = _find_button(modal_btns, r"đóng|ok|xác\s*nhận") or (modal_btns[0] if len(modal_btns) == 1 else None)
        if close_dlg is not None:
            return _make_action(close_dlg, reason="đóng hộp thoại thông báo")

    if context_id == "tien_sanh":
        return plan_tien_sanh(snapshot, ctx, llm_tools, step_calls)
    if context_id == "khi_ap":
        return plan_khi_ap(snapshot, ctx, llm_tools, step_calls)
    if context_id == "muc_luc":
        return plan_muc_luc(snapshot, ctx, llm_tools, step_calls)
    if context_id == "thu_ngan":
        return plan_thu_ngan(snapshot, ctx, llm_tools, step_calls)
    return None
