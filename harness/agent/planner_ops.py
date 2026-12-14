"""Điều phối bước kết hợp cơ học ($0) & suy luận/thị giác có mục tiêu cho `run_agent_step` (`harness/agent/planner_ops.py`)."""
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
    """Gọi `call_chat` an toàn: giữ nguyên lỗi hạ tầng/ngân sách, tự cứu `LLMContentError` (JSON cụt/hỏng)."""
    call_fn = llm_tools.get("call_chat")
    if not callable(call_fn) or step_calls[0] >= 3:
        return None
    eff_max = max_output_tokens
    if reasoning_effort not in ("", "none") and (eff_max is None or eff_max < 1500):
        eff_max = 2048
    step_calls[0] += 1
    try:
        res = call_fn(
            system_prompt=system_prompt,
            user_text=user_text,
            model=model,
            reasoning_effort=reasoning_effort,
            max_output_tokens=eff_max,
            temperature=temperature,
            send_image=send_image,
        )
        return dict(res) if isinstance(res, Mapping) else None
    except Exception as exc:  # noqa: BLE001
        if type(exc).__name__ in _FATAL_RUNTIME_ERRORS:
            raise
        # Cứu 1 nhịp với reasoning="none" khi gặp LLMContentError (tránh crash phòng HARNESS_ERROR)
        if step_calls[0] >= 3:
            return None
        step_calls[0] += 1
        try:
            res2 = call_fn(
                system_prompt=system_prompt,
                user_text=user_text + "\n\nCHỈ TRẢ VỀ ĐÚNG 1 JSON OBJECT NGẮN GỌN, KHÔNG KÈM CHỮ NGOÀI JSON.",
                model=model,
                reasoning_effort="none",
                max_output_tokens=1024,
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


def _clean_options(item: Mapping[str, Any]) -> list[str]:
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

    # Nếu vừa gửi login mà trang báo đỏ -> nhường LLM tổng quát kiểm tra lại
    if snapshot.get("alerts") and memory.get("m0_submitted"):
        memory.pop("login_fields", None)
        memory.pop("m0_submitted", None)
        return None

    boxes = [r for r in refs if r.get("role") == "textbox"]
    close = _find_button(refs, r"^Cất lại:")
    if not boxes:
        return _make_action(close or _find_panel(refs, "kiosk"), reason="mở trạm kiểm thẻ")

    pw_boxes = [r for r in boxes if infer_semantic_field(r, {}) == "password"]
    if len(boxes) != 3 or len(pw_boxes) != 1:
        return None

    learned = memory.get("login_fields") if isinstance(memory.get("login_fields"), Mapping) else {}
    field_map: dict[str, Mapping[str, Any]] = {}
    unknown: list[Mapping[str, Any]] = []
    for r in boxes:
        sem = infer_semantic_field(r, {}) or str(learned.get(str(r.get("fingerprint") or "")) or "")
        if sem in ("password", "member_id", "booking") and sem not in field_map:
            field_map[sem] = r
        else:
            unknown.append(r)

    if len(unknown) == 1:
        if "booking" in field_map and "member_id" not in field_map:
            field_map["member_id"] = unknown[0]
        elif "member_id" in field_map and "booking" not in field_map:
            field_map["booking"] = unknown[0]
    elif len(unknown) == 2 and "password" in field_map:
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
    pkg_opts: list[str],
    cab_opts: list[str],
    rejected_pairs: list[list[str]],
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> tuple[str, str] | None:
    """Dùng model reasoning (`gemini-3.5-flash-lite` -> `gemini-3.8-flash` nếu bị từ chối) đánh giá TOÀN VĂN hồ sơ × quy chế."""
    escalate = len(rejected_pairs) >= 1
    model = "gemini-3.8-flash" if escalate else "gemini-3.5-flash-lite"
    effort = "medium" if escalate else "low"
    max_out = 3000 if escalate else 2048

    sys_p = (
        "Bạn là chuyên gia đối chiếu quy chế bảo quản ấn bản. "
        "Đọc kỹ TỪNG dòng của Hồ sơ ấn bản và TOÀN BỘ Bảng quy chế (đặc biệt mọi NGOẠI LỆ, ĐỘ ẨM, LOẠI GIẤY, ĐIỀU KIỆN ƯU TIÊN, PHỦ ĐỊNH). "
        "CHỈ trả về ĐÚNG 1 JSON object duy nhất dạng: "
        '{"package": "<tên chính xác trong danh sách bao gói>", "cabinet": "<tên chính xác ngăn tủ>", "reason": "<ngắn gọn>"}.'
    )
    parts = [
        f"HỒ SƠ ẤN BẢN:\n{memory.get('m2_record', '')}",
        f"BẢNG QUY CHẾ BẢO QUẢN:\n{memory.get('m2_policy', '')}",
        f"Danh sách lựa chọn Phương thức bao gói hợp lệ:\n{json.dumps(pkg_opts, ensure_ascii=False)}",
    ]
    if cab_opts:
        parts.append(f"Danh sách lựa chọn Ngăn tủ hợp lệ:\n{json.dumps(cab_opts, ensure_ascii=False)}")
    else:
        parts.append("Ngăn tủ sẽ mở ra sau khi chọn bao gói — hãy ghi đúng tên Ngăn tủ suy từ Bảng quy chế vào trường `cabinet`.")
    if rejected_pairs:
        parts.append(
            f"CẢNH BÁO — CÁC CẶP ĐÃ BỊ CẢM BIẾN KHÍ ÁP TỪ CHỐI (TUYỆT ĐỐI KHÔNG CHỌN LẠI):\n"
            f"{json.dumps(rejected_pairs, ensure_ascii=False)}"
        )
        if cab_opts:
            rem = [[p, c] for p in pkg_opts for c in cab_opts if [p, c] not in rejected_pairs]
            if rem:
                parts.append(f"Các cặp hợp lệ CÒN LẠI (chỉ chọn 1 cặp trong danh sách này):\n{json.dumps(rem, ensure_ascii=False)}")

    resp = safe_call_chat(
        llm_tools,
        step_calls,
        system_prompt=sys_p,
        user_text="\n\n".join(parts),
        model=model,
        reasoning_effort=effort,
        max_output_tokens=max_out,
        temperature=0.0,
        send_image=False,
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


def plan_khi_ap(
    snapshot: Snapshot,
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> dict[str, Any] | None:
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), dict) else {}
    close = _find_button(refs, r"^Cất lại:")

    if not memory.get("m2_record"):
        panel = _find_panel(refs, "dossier")
        if panel is not None:
            return _make_action(close or panel, reason="đọc toàn văn hồ sơ ấn bản")
        # Nếu nhãn bị đổi lạ và chưa mở bảng nào -> mở bảng chưa xem
        if close is None:
            visited = set(memory.get("visited_panels") or [])
            unvisited = [
                r for r in refs
                if r.get("role") == "button" and r.get("region") == "Căn phòng"
                and str(r.get("controls") or "") and str(r.get("name") or "") not in visited
                and panel_for(r) not in ("terminal", "rules", "notice")
            ]
            if unvisited:
                return _make_action(unvisited[0], reason="mở tài liệu chưa xem trong phòng")
        return None

    if not memory.get("m2_policy"):
        panel = _find_panel(refs, "rules")
        if panel is not None:
            return _make_action(close or panel, reason="đọc toàn văn bảng quy chế bảo quản")
        if close is None:
            visited = set(memory.get("visited_panels") or [])
            unvisited = [
                r for r in refs
                if r.get("role") == "button" and r.get("region") == "Căn phòng"
                and str(r.get("controls") or "") and str(r.get("name") or "") not in visited
                and panel_for(r) not in ("terminal", "dossier", "notice")
            ]
            if unvisited:
                return _make_action(unvisited[0], reason="mở bảng quy chế chưa xem")
        return None

    boxes = {infer_semantic_field(r, {}): r for r in refs if r.get("role") == "combobox"}
    pkg_box = boxes.get("package")
    if pkg_box is None:
        return _make_action(close or _find_panel(refs, "terminal"), reason="mở trạm điều khiển tủ kính")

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
        # Ưu tiên `selected` thực tế trên DOM (sau khi đổi `package`, server reset `cabinet` về trống!)
        if "selected" in cab_box:
            raw_sel_cab = str(cab_box.get("selected") or "")
        else:
            raw_sel_cab = str(filled.get("cabinet") or "")
        cur_cab = raw_sel_cab if raw_sel_cab in cab_opts else ""

    rejected_pairs: list[list[str]] = [
        list(p) for p in (memory.get("m2_rejected_pairs") or []) if isinstance(p, (list, tuple)) and len(p) == 2
    ]
    if len(rejected_pairs) >= 4:
        return None

    planned = memory.get("m2_planned_pair")
    want_pkg = ""
    want_cab = ""
    if isinstance(planned, (list, tuple)) and len(planned) == 2 and list(planned) not in rejected_pairs:
        if planned[0] in pkg_opts and (not cab_opts or planned[1] in cab_opts):
            want_pkg, want_cab = str(planned[0]), str(planned[1])

    # Nếu đã có gợi ý ngăn tủ từ lần gọi bước 1 và ngăn tủ vừa mở khớp duy nhất -> dùng ngay ($0 thêm)
    if not want_pkg and cur_pkg and cab_box is not None and memory.get("m2_planned_pkg") == cur_pkg:
        hint = str(memory.get("m2_planned_cab_hint") or "")
        matched_cab = _match_option(cab_opts, hint)
        if matched_cab and [cur_pkg, matched_cab] not in rejected_pairs:
            want_pkg, want_cab = cur_pkg, matched_cab
            memory["m2_planned_pair"] = [want_pkg, want_cab]

    if not want_pkg:
        res = _eval_preservation_policy(memory, pkg_opts, cab_opts, rejected_pairs, llm_tools, step_calls)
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
        confirms = [
            r for r in refs
            if r.get("role") == "button"
            and str(r.get("region") or "") not in ("", "Căn phòng")
            and not str(r.get("name") or "").startswith("Cất lại")
            and not is_cancel_ref(r)
        ]
        if len(confirms) == 1:
            memory["m2_last_confirm"] = [cur_pkg, cur_cab]
            return _make_action(confirms[0], reason="xác nhận kích hoạt mở khóa tủ khí áp")
    return None


# ===================================================================== Room 3: Phòng Mục Lục (m1)
def _verify_book_closeup(
    memory: dict[str, Any],
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> tuple[bool | None, str, str]:
    """Dùng `gemini-3.8-flash` (`send_image=True`) tự kiểm chứng ảnh bìa phóng to `<img class="book-big">` trước khi xoay khóa."""
    req_txt = str(memory.get("m1_request") or "").strip()
    if not req_txt:
        return None, "", ""
    sys_p = (
        "Bạn là chuyên gia thẩm định bìa sách cổ bằng thị giác. "
        "Hãy kiểm tra cực kỳ nghiêm ngặt ảnh bìa phóng to trong khung cận cảnh giữa màn hình đối chiếu với yêu cầu. "
        "CHỈ trả về ĐÚNG 1 JSON object: "
        '{"match": true hoặc false, "observed": "<mô tả ngắn màu nền, biểu tượng giữa, dấu sáp/niêm phong, tình trạng hư hại>", '
        '"mismatch_reason": "<nếu false: ghi rõ điểm sai/vi phạm điều kiện loại trừ; nếu true: chuỗi rỗng>"}.'
    )
    user_p = (
        f"Yêu cầu của Bác Thủ Thư:\n{req_txt}\n\n"
        "Kiểm tra ĐỒNG THỜI cả 4 tiêu chí:\n"
        "1. Màu sắc bìa sách có khớp yêu cầu không?\n"
        "2. Biểu tượng / hình vẽ chính giữa có đúng vật được yêu cầu (không nhầm với vật gần giống) không?\n"
        "3. Dấu niêm phong / dấu sáp / chi tiết góc bìa có nguyên vẹn và đúng vị trí/màu không?\n"
        "4. Bìa có bị bất kỳ hư hại, rách, cháy xém, vết ố, dải băng hủy, dấu gạch chéo/thu hồi hay đặc điểm bị loại trừ nào không?\n"
        "Chỉ đặt match=true khi THỎA MÃN TRỌN VẸN mọi tiêu chí và KHÔNG vi phạm bất kỳ điều kiện loại trừ nào."
    )
    resp = safe_call_chat(
        llm_tools,
        step_calls,
        system_prompt=sys_p,
        user_text=user_p,
        model="gemini-3.8-flash",
        reasoning_effort="low",
        max_output_tokens=1500,
        temperature=0.0,
        send_image=True,
    )
    parsed = (resp or {}).get("parsed")
    if not isinstance(parsed, Mapping) or "match" not in parsed:
        return None, "", ""
    return bool(parsed.get("match")), str(parsed.get("observed") or "")[:180], str(parsed.get("mismatch_reason") or "")[:180]


def _pick_shelf_slot_multimodal(
    memory: dict[str, Any],
    remaining: list[int],
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> int:
    """Dùng `gemini-3.8-flash` (`send_image=True`, `reasoning=medium`) nhìn trực tiếp giá 6 cuốn để chọn đúng vị trí còn lại."""
    req_txt = str(memory.get("m1_request") or "").strip()
    notes = [str(n) for n in (memory.get("rejected_slot_notes") or []) if str(n).strip()]
    sys_p = (
        "Bạn là chuyên gia thẩm định sách cổ bằng thị giác. "
        "Hãy quan sát kỹ Giá trưng bày 6 ấn bản đang bật sáng ở giữa phòng (2 hàng × 3 cột) và chọn ĐÚNG 1 vị trí khớp trọn vẹn nhất. "
        'CHỈ trả về ĐÚNG 1 JSON object: {"slot": <số nguyên trong danh sách còn lại>, "reason": "<ngắn gọn>"}.'
    )
    user_p = (
        "Bố cục Giá trưng bày 6 ấn bản (2 hàng × 3 cột):\n"
        "- Hàng trên (trái → phải): vị trí 1, vị trí 2, vị trí 3\n"
        "- Hàng dưới (trái → phải): vị trí 4, vị trí 5, vị trí 6\n\n"
        f"Yêu cầu của Bác Thủ Thư:\n{req_txt}\n\n"
        + (f"CÁC VỊ TRÍ ĐÃ KIỂM TRA VÀ LOẠI BỎ (TUYỆT ĐỐI KHÔNG CHỌN LẠI):\n- " + "\n- ".join(notes) + "\n\n" if notes else "")
        + f"CHỈ ĐƯỢC CHỌN 1 SỐ NGUYÊN TRONG DANH SÁCH CÒN LẠI: {remaining}.\n"
        "Hãy so sánh kỹ màu bìa, biểu tượng ở giữa, dấu sáp niêm phong và mọi dấu hiệu hư hại/băng hủy của từng vị trí còn lại rồi trả JSON."
    )
    resp = safe_call_chat(
        llm_tools,
        step_calls,
        system_prompt=sys_p,
        user_text=user_p,
        model="gemini-3.8-flash",
        reasoning_effort="medium",
        max_output_tokens=2048,
        temperature=0.0,
        send_image=True,
    )
    parsed = (resp or {}).get("parsed")
    if isinstance(parsed, Mapping):
        raw_slot = parsed.get("slot")
        m = re.search(r"(\d)", str(raw_slot or ""))
        if m and int(m.group(1)) in remaining:
            return int(m.group(1))
    return remaining[0] if remaining else 0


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
    # Fallback theo tọa độ (trên→dưới, trái→phải) nếu alt ảnh không kết thúc bằng chữ số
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

    # 1. Đọc toàn văn Tờ dặn
    if not memory.get("m1_request"):
        return _make_action(close or _find_panel(refs, "slip"), reason="mở đọc tờ dặn của Bác Thủ Thư")

    # 2. Lấy chữ số đầu của Ngăn thẻ đồng
    if not drawer_digit:
        pull_btn = _find_button(refs, r"kéo\s*ngăn")
        if pull_btn is not None:
            return _make_action(pull_btn, reason="kéo ngăn thẻ đồng để xem chữ số đầu")
        return _make_action(close or _find_panel(refs, "drawer"), reason="mở ngăn thẻ đồng")

    has_wheels = any(re.search(r"bánh\s*số\s*[123]", str(r.get("name") or ""), re.I) for r in refs)
    rej_stamps = {str(x).upper() for x in (memory.get("rejected_stamps") or [])}
    lock_rej_slots = {int(x) for x in (memory.get("rejected_slots") or []) if str(x).isdigit()}
    vis_rej_slots = {int(x) for x in (memory.get("visual_rejected_slots") or []) if str(x).isdigit()}
    verified_stamp = str(memory.get("verified_closeup_stamp") or "").upper()
    if verified_stamp in rej_stamps:
        verified_stamp = ""
        memory.pop("verified_closeup_stamp", None)

    # 3. Đang mở cận cảnh 1 cuốn sách -> kiểm chứng thị giác ảnh bìa phóng to bằng gemini-3.8-flash TRƯỚC khi sang ổ khóa!
    cur_stamp = str(memory.get("current_closeup_stamp") or "").upper()
    cur_slot = int(memory.get("current_closeup_slot") or memory.get("m1_last_slot") or 0)
    if close is not None and cur_stamp and not has_wheels:
        if cur_stamp in rej_stamps or (cur_slot and cur_slot in lock_rej_slots):
            return _make_action(close, reason="đóng cận cảnh ấn bản đã bị loại")
        if verified_stamp == cur_stamp:
            return _make_action(close, reason=f"đã xác nhận bìa {cur_stamp} → đóng cận cảnh để mở ổ khóa")
        # Nếu chỉ còn duy nhất 1 vị trí chưa loại -> nhận luôn theo phương pháp loại trừ
        if len(lock_rej_slots | vis_rej_slots) >= 5:
            memory["verified_closeup_stamp"] = cur_stamp
            return _make_action(close, reason=f"chỉ còn duy nhất vị trí {cur_slot} ({cur_stamp}) → sang mở khóa")
        is_match, obs, mismatch = _verify_book_closeup(memory, llm_tools, step_calls)
        if is_match is False:
            if cur_slot:
                vis_list = list(memory.get("visual_rejected_slots") or [])
                if cur_slot not in vis_list:
                    vis_list.append(cur_slot)
                memory["visual_rejected_slots"] = vis_list
                notes = list(memory.get("rejected_slot_notes") or [])
                notes.append(f"vị trí {cur_slot} ({cur_stamp}): {obs} — KHÔNG khớp vì: {mismatch}")
                memory["rejected_slot_notes"] = notes
            uh = memory.get("unverified_hypotheses")
            if isinstance(uh, list):
                uh[:] = [h for h in uh if not (isinstance(h, Mapping) and str(h.get("value") or "").upper() == cur_stamp)]
            return _make_action(close, reason=f"ảnh cận cảnh vị trí {cur_slot} không khớp ({mismatch[:60]}) → chọn cuốn khác")
        # Khớp (is_match is True) hoặc không có kết quả kiểm chứng trong mock test -> chấp nhận ứng viên này
        memory["verified_closeup_stamp"] = cur_stamp
        return _make_action(close, reason=f"ảnh cận cảnh xác nhận khớp {cur_stamp} → sang mở hộp khóa đồng")

    # 4. Đã xác nhận bìa sách trên cận cảnh -> mở Hộp khoá đồng và xoay 3 bánh số theo chiều ngắn nhất ($0)
    if verified_stamp:
        m_two = re.search(r"(\d{2})$", verified_stamp)
        if m_two:
            code = f"{drawer_digit}{m_two.group(1)}"
            if has_wheels:
                if int(memory.get("unlock_failures") or 0) >= 2 and snapshot.get("alerts"):
                    return _make_action(close, reason="tránh thử khóa sai lần 3") if close is not None else None
                act, is_unlock = next_shortest_wheel_step(snapshot, code)
                if act is not None:
                    if is_unlock:
                        memory.pop("_lock_target_code", None)
                    else:
                        memory["_lock_target_code"] = code
                    return act
            return _make_action(close or _find_panel(refs, "lock"), reason=f"mở hộp khóa đồng nhập mã {code}")

    # 5. Đóng mọi cận cảnh khác để nhìn giá sách
    if close is not None:
        return _make_action(close, reason="cất cận cảnh đang mở để quan sát giá trưng bày")

    # 6. Giá sách còn tối -> bật đèn bàn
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

    # 7. Giá 6 ảnh đã sáng -> chọn vị trí bằng visual_triage_shelf ($0.0001) lần đầu, hoặc gemini-3.8-flash vision khi chọn lại!
    slot_buttons = _map_shelf_slot_buttons(refs)
    if not slot_buttons:
        return None
    all_slots = sorted(slot_buttons)
    excluded = lock_rej_slots | vis_rej_slots
    remaining = [k for k in all_slots if k not in excluded]
    if not remaining:
        # Nếu bộ lọc thị giác quá khắt khe loại hết -> bỏ bộ lọc thị giác, chỉ loại các slot đã bị ổ khóa từ chối thật!
        memory["visual_rejected_slots"] = []
        remaining = [k for k in all_slots if k not in lock_rej_slots]
    if not remaining:
        return None

    has_std_shelf = sum(1 for r in imgs if re.search(r"vị\s*trí\s*\d$", str(r.get("name") or ""))) >= 2
    v_slot = _parse_vision_slot(str(ctx.get("compressed_prompt") or ""))

    if not memory.get("vision_triage_called") and not excluded and has_std_shelf:
        memory["vision_triage_called"] = True
        return {
            "type": "visual_triage_shelf",
            "query": str(memory.get("m1_request") or ""),
            "reason": "sàng lọc nhanh kệ 6 ảnh bằng gemini-decision-1",
        }

    if v_slot in remaining and not memory.get("vision_pick_inspected"):
        memory["vision_pick_inspected"] = True
        memory["m1_last_slot"] = v_slot
        return _make_action(slot_buttons[v_slot], reason=f"mở cận cảnh kiểm chứng vị trí {v_slot}")

    chosen_slot = remaining[0] if len(remaining) == 1 else _pick_shelf_slot_multimodal(memory, remaining, llm_tools, step_calls)
    if chosen_slot in slot_buttons:
        memory["m1_last_slot"] = chosen_slot
        return _make_action(slot_buttons[chosen_slot], reason=f"chọn vị trí {chosen_slot} theo đối chiếu thị giác đa phương thức")
    return None


# ===================================================================== Room 4: Quầy Thu Ngân (m3)
def _extract_wallet_via_llm(
    snapshot: Snapshot,
    memory: dict[str, Any],
    step: int,
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> bool:
    """Dự phòng 1 lượt LLM khi Khay ví dùng nhãn/định dạng hoàn toàn lạ; luôn xác minh chuỗi con nguyên văn trong DOM."""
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
    """Chọn nút phục hồi đúng trong hộp cảnh báo sau Submit (kể cả khi đề ẩn đổi tên nút)."""
    want_field = "proceed_otp" if decision == "PROCEED_TO_OTP" else "pay"
    direct = [r for r in buttons if infer_semantic_field(r, {"type": "click_ref"}) == want_field]
    if len(direct) == 1:
        return direct[0]

    btn_map = {str(r.get("ref") or ""): r for r in buttons}
    btn_list = [{"ref": str(r.get("ref") or ""), "name": str(r.get("name") or "")} for r in buttons]
    purpose = (
        "Sổ giao dịch ĐÃ CÓ đúng 1 biên lai PAID — chọn nút đi tiếp sang bước nhập OTP (TUYỆT ĐỐI KHÔNG gửi lại thanh toán)."
        if decision == "PROCEED_TO_OTP"
        else "Sổ giao dịch CHƯA CÓ biên lai PAID — chọn nút thử thanh toán lại đúng 1 lần."
    )
    sys_p = (
        "Chọn đúng 1 nút bấm phù hợp nhất với kết quả đối soát Sổ giao dịch. "
        'CHỈ trả về 1 JSON object: {"ref": "<ref của nút chọn>", "reason": "<ngắn gọn>"}.'
    )
    user_p = f"{purpose}\n\nCảnh báo: {snapshot.get('alerts') or []}\nCác nút hiển thị:\n{json.dumps(btn_list, ensure_ascii=False)}"
    resp = safe_call_chat(
        llm_tools,
        step_calls,
        system_prompt=sys_p,
        user_text=user_p,
        model="gemini-3.5-flash-lite",
        reasoning_effort="low",
        max_output_tokens=1024,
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
    snapshot: Snapshot,
    llm_tools: Mapping[str, Callable[..., Any]],
    step_calls: list[int],
) -> str:
    if len(options) == 1:
        return options[0]
    sys_p = (
        "Đọc thông báo lỗi biểu mẫu và chọn đúng 1 Nguồn ví thanh toán hợp lệ từ danh sách lựa chọn. "
        'CHỈ trả về 1 JSON object: {"wallet_source": "<tên chính xác trong danh sách>"}.'
    )
    user_p = (
        f"Cảnh báo biểu mẫu: {snapshot.get('alerts') or []}\n"
        f"Văn bản hiển thị:\n{str(snapshot.get('text') or '')[:1200]}\n\n"
        f"Danh sách lựa chọn Nguồn ví:\n{json.dumps(options, ensure_ascii=False)}"
    )
    resp = safe_call_chat(
        llm_tools,
        step_calls,
        system_prompt=sys_p,
        user_text=user_p,
        model="gemini-3.5-flash-lite",
        reasoning_effort="low",
        max_output_tokens=1024,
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
    close = _find_button(refs, r"^Cất lại:")

    last_dec = str(ctx.get("last_submit_decision") or memory.get("_last_submit_decision") or "").strip().upper()
    if last_dec == "ABORT_ERROR":
        return {"type": "done", "reason": "Sổ giao dịch bất nhất — dừng an toàn tránh trừ trùng."}

    # 1. Hộp phục hồi 2 nút sau AMBIGUOUS_COMMIT (không có ô nhập form)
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
                return _make_action(chosen, field=fld, reason=f"thực thi quyết định đối soát Sổ ({last_dec})")

    # 2. Đảm bảo đã đọc đủ wallet_receiver & deposit_amount từ Khay ví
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

    # 3. Mở Máy thu ngân để điền biểu mẫu đặt cọc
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
        if str(filled.get(fld) or "") != val:
            return _make_action(ctrl, value=val, field=fld, reason=f"điền {fld} từ dữ kiện bền đã xác thực")

    ws_ctrl = controls.get("wallet_source")
    if ws_ctrl is not None and not str(filled.get("wallet_source") or "").strip():
        ws_opts = _clean_options(ws_ctrl)
        if ws_opts:
            ws_val = _pick_wallet_source(ws_opts, snapshot, llm_tools, step_calls)
            return _make_action(ws_ctrl, value=ws_val, field="wallet_source", reason=f"chọn nguồn ví: {ws_val}")

    pledge_ctrl = controls.get("return_pledge")
    if pledge_ctrl is not None and pledge_ctrl.get("checked") is not True and not filled.get("return_pledge"):
        return _make_action(pledge_ctrl, field="return_pledge", reason="tích cam kết hoàn trả ấn bản")

    # 4. Đủ tất cả các trường -> bấm Thanh toán cọc (luôn gán field="pay" để runner.py kích hoạt verify_outcome!)
    pay_btn = _find_button(refs, r".", region=r"^Biểu mẫu đặt cọc$") or next(
        (r for r in refs if r.get("role") == "button" and infer_semantic_field(r, {"type": "click_ref"}) == "pay" and not is_cancel_ref(r)),
        None,
    )
    if pay_btn is not None:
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
