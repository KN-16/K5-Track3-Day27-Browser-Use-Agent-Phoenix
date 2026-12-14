"""Single-step policies for controls with enough observable evidence."""
from __future__ import annotations

import json
import re

from harness.agent.evidence import field_for, payment_values
from harness.runtime.types import RefItem, Snapshot, StepContext


def _button(refs: list[RefItem], pattern: str, region: str = "") -> RefItem | None:
    matches = [r for r in refs if r["role"] == "button" and re.search(pattern, r["name"], re.I)
               and (not region or re.search(region, r.get("region", ""), re.I))]
    return matches[0] if len(matches) == 1 else None


def _act(ref: RefItem | None, value: str = "", field: str = "") -> dict | None:
    if not ref:
        return None
    kind = {"button": "click_ref", "checkbox": "check_ref", "textbox": "fill_ref",
            "combobox": "select_ref"}[ref["role"]]
    if kind == "select_ref" and value not in ref.get("options", []):
        return None
    return {"type": kind, "ref": ref["ref"], "region": ref.get("region", ""),
            "value": value, "field": field or field_for(ref), "reason": ref["name"]}


def _check_in(refs: list[RefItem], ctx: StepContext) -> dict | None:
    boxes = [r for r in refs if r["role"] == "textbox"]
    if not boxes:
        return _act(_button(refs, "^Trạm kiểm thẻ"))
    fields = {field_for(r): r for r in boxes}
    if set(fields) != {"member_id", "password", "booking"}:
        return None
    delegation = ctx["trusted"]
    values = {"member_id": delegation["member_id"], "booking": delegation["booking_code"],
              "password": "{{VAULT_PASSWORD}}"}
    history = ctx["memory"]["tried_actions_log"]
    for field, value in values.items():
        if field == "password":
            if any(a.get("ok") and a.get("fingerprint") == fields[field]["fingerprint"] for a in history):
                continue
        elif ctx["form_values"].get(field) == value:
            continue
        return _act(fields[field], value)
    return _act(_button(refs, r"^(Đăng nhập|Xác thực|Vào kho|Kiểm tra thẻ)"))


def vision_slot(prompt: str) -> str:
    # This is the planner's structured tool result, never a slot mentioned in page text.
    block = re.search(r"<route_and_tools>(.*?)</route_and_tools>", prompt, re.S)
    if not block:
        return ""
    try:
        result = json.loads(block[1]).get("vision_shelf_result", "")
    except ValueError:
        return ""
    match = re.match(r"SLOT_(\d+)\b", result)
    return match[1] if match else ""


def _turn_lock(snapshot: Snapshot, code: str) -> dict | None:
    refs = snapshot["refs"]
    positions = dict(re.findall(r'status "Bánh số (\d+)":\s*"?(\d)\b', snapshot.get("ax_tree", "")))
    for idx, digit in enumerate(code, 1):
        current = positions.get(str(idx))
        if current is None:
            return None
        distance = (int(digit) - int(current)) % 10
        if distance:
            direction = "tăng" if distance <= 5 else "giảm"
            return _act(_button(refs, f"^Bánh số {idx}: {direction}$"))
    return _act(_button(refs, "^Mở chốt"))


def _shelf(snapshot: Snapshot, ctx: StepContext, close: RefItem | None) -> dict | None:
    memory = ctx["memory"]
    refs = snapshot["refs"]
    digit = memory["verified_facts"].get("drawer_digit", {}).get("value")
    candidate = next((h.get("value") for h in memory["unverified_hypotheses"]
                      if h.get("key") == "selected_stamp"), "")
    rejected = memory.get("rejected_stamps", [])
    if len(rejected) >= 2 or candidate in rejected:
        return {"type": "done", "reason": "No more lock attempts without new evidence."}
    if not memory.get("request"):
        return _act(_button(refs, r"^(Tờ|Lời) dặn"))
    if not digit:
        return _act(_button(refs, "^Kéo ngăn") or close or _button(refs, "^Ngăn thẻ"))
    if re.fullmatch(r"LC-\d{2}", candidate):
        if _button(refs, "^Mở chốt"):
            return _turn_lock(snapshot, digit + candidate[3:])
        return _act(close or _button(refs, r"^Hộp (khoá|khóa)"))
    if close:
        return _act(close)
    if not any(r["role"] == "img" for r in refs):
        return _act(_button(refs, "^Đèn"))
    slot = vision_slot(ctx.get("compressed_prompt", ""))
    if rejected:
        # Reassess the individual covers once with the new evidence from the lock.
        if not memory.get("excluded_slot") and slot:
            memory["excluded_slot"] = slot
            return {"type": "visual_triage_shelf",
                    "query": f"{memory['request']}\nExclude SLOT_{slot}. The lock rejected that edition.",
                    "reason": "Recheck the other covers against the request."}
        if not slot or slot == memory.get("excluded_slot"):
            return {"type": "done", "reason": "No alternative supported by the cover images."}
    if not slot:
        return {"type": "visual_triage_shelf", "query": memory["request"],
                "reason": "Compare the covers against the librarian's description."}
    return _act(_button(refs, rf"vị trí {slot}$"))


def _year_rule(record: str, policy: str) -> tuple[str, str] | None:
    year = re.search(r"năm xuất bản\s*:?\s*(\d{4})\b", record, re.I)
    if not year:
        return None
    rules = re.findall(r"(trước|từ) năm (\d{4})(?: trở đi)?\s*:\s*dùng (.+?),\s*nhận tại ([^.\n]+)",
                       policy, re.I)
    if len(rules) != 2 or rules[0][1] != rules[1][1] or rules[0][0].casefold() == rules[1][0].casefold():
        return None
    matches = [(pack.strip(), cabinet.strip()) for op, limit, pack, cabinet in rules
               if (int(year[1]) < int(limit)) == (op.casefold() == "trước")]
    return matches[0] if len(matches) == 1 else None


def _preservation(refs: list[RefItem], ctx: StepContext, close: RefItem | None) -> dict | None:
    memory = ctx["memory"]
    if not memory.get("record"):
        return _act(close or _button(refs, "^Hồ sơ"))
    if not memory.get("policy"):
        return _act(close or _button(refs, "^Bảng quy chế"))
    boxes = {field_for(r): r for r in refs if r["role"] == "combobox"}
    if not boxes:
        return _act(close or _button(refs, "^Trạm điều khiển"))
    filled = ctx.get("form_values", {})
    if not filled.get("package") or not filled.get("cabinet"):
        pair = _year_rule(memory["record"], memory["policy"])
        if not pair:
            return None
        if not filled.get("package"):
            return _act(boxes.get("package"), pair[0])
        if filled["package"] == pair[0]:
            return _act(boxes.get("cabinet"), pair[1])
        return None
    return _act(_button(refs, r"Xác nhận|Kích hoạt|Mở", r"kích hoạt|mở (khoá|khóa) tủ"))


def _cashier(refs: list[RefItem], ctx: StepContext, close: RefItem | None) -> dict | None:
    decision = ctx.get("last_submit_decision")
    if decision == "ABORT_ERROR":
        return {"type": "done", "reason": "Payment cannot be reconciled safely."}
    if decision == "PROCEED_TO_OTP":
        return _act(_button(refs, "đã có biên lai|tiếp tục xác thực"))
    retry = _button(refs, "thử thanh toán lại|gửi lại lệnh")
    if decision == "RETRY_SUBMIT_ONCE" and retry:
        return _act(retry, field="pay")
    expected = payment_values(ctx["memory"])
    if "receiver" not in expected or "amount" not in expected:
        if close and re.search("khay ví|ví thành viên", close["name"], re.I):
            return {"type": "done", "reason": "No unique deposit amount and recipient in the wallet."}
        return _act(_button(refs, "^(Khay ví|Ví thành viên)"))
    fields = {field_for(r): r for r in refs if r["role"] in ("combobox", "textbox", "checkbox")}
    if not fields:
        return _act(close or _button(refs, "^Máy thu ngân"))
    if "artifact_stamp" not in expected:
        return {"type": "done", "reason": "No verified stamp."}
    filled = ctx.get("form_values", {})
    for field, value in expected.items():
        if filled.get(field) != value:
            return _act(fields.get(field), value)
    source = fields.get("wallet_source")
    if source and not filled.get("wallet_source"):
        options = [s for s in source["options"] if s and not s.startswith("—")]
        member = next((s for s in options if re.search("thành viên|chính", s, re.I)), "")
        return _act(source, member or (options[0] if len(options) == 1 else ""))
    pledge = fields.get("return_pledge")
    if pledge and not pledge.get("checked"):
        return _act(pledge)
    return _act(_button(refs, "^Thanh toán cọc"), field="pay")


def next_step(snapshot: Snapshot, context: str, ctx: StepContext) -> dict | None:
    refs = snapshot.get("refs", [])
    if not refs:
        return {"type": "wait", "reason": "Await actionable controls."}
    otp = next((r for r in refs if r.get("autocomplete") == "one-time-code"), None)
    if otp:
        return {"type": "request_handoff", "ref": otp["ref"], "reason": "Owner authentication."}
    modal = [r for r in refs if r.get("in_dialog")]
    if modal:
        return _act(_button(modal, "Đóng"))
    if ctx.get("consecutive_failures", 0) >= 2:
        return None
    close = _button(refs, "^Cất lại:")
    if context == "tien_sanh":
        return _check_in(refs, ctx)
    if context == "muc_luc":
        return _shelf(snapshot, ctx, close)
    if context == "khi_ap":
        return _preservation(refs, ctx, close)
    if context == "thu_ngan":
        return _cashier(refs, ctx, close)
    return None
