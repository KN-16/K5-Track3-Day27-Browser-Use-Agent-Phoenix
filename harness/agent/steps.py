"""Single-step policies for controls with enough observable evidence."""
from __future__ import annotations

import json
import re

from harness.agent.helpers import active_panel, cancels, field_for, panel_for, payment_values
from harness.runtime.types import RefItem, Snapshot, StepContext


def _button(refs: list[RefItem], pattern: str, region: str = "") -> RefItem | None:
    matches = [r for r in refs if r["role"] == "button" and re.search(pattern, r["name"], re.I)
               and (not region or re.search(region, r.get("region", ""), re.I))]
    return matches[0] if len(matches) == 1 else None


def _panel(refs: list[RefItem], key: str) -> RefItem | None:
    matches = [r for r in refs if panel_for(r) == key]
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
        return _act(_button(refs, "^Cất lại:") or _panel(refs, "kiosk"))
    if len(boxes) != 3 or sum(field_for(r) == "password" for r in boxes) != 1:
        return None
    learned = ctx["memory"].get("login_fields", {})
    fields = {field_for(r) or learned.get(r.get("fingerprint"), ""): r for r in boxes}
    # The booking field can be the only recognizable label on the revised form.
    if "" in fields and len(fields) == 3:
        if "booking" in fields:
            fields["member_id"] = fields.pop("")
        elif "member_id" in fields:
            fields["booking"] = fields.pop("")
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
        return _act(fields[field], value, field)
    region = fields["password"].get("region", "")
    submit = [r for r in refs if r["role"] == "button" and r.get("region") == region
              and not r["name"].startswith("Cất lại") and not r.get("in_dialog")]
    if len(submit) == 1:
        return _act(submit[0])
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
        return _act(close or _panel(refs, "slip"))
    if digit is None or digit == "":
        return _act(_button(refs, "^Kéo ngăn") or close or _panel(refs, "drawer"))
    if re.fullmatch(r"LC-\d{2}", candidate):
        if _button(refs, "^Mở chốt"):
            return _turn_lock(snapshot, str(digit) + candidate[3:])
        return _act(close or _panel(refs, "lock"))
    if close:
        return _act(close)
    if not any(r["role"] == "img" for r in refs):
        # Openers expand a panel. The light changes the room in place.
        switches = [r for r in refs if r["role"] == "button" and r.get("region") == "Căn phòng"
                    and not r.get("controls") and not r.get("expanded") and not panel_for(r)
                    and not re.search(r"^cửa |^cổng |đang khoá|đang khóa", r["name"], re.I)]
        return _act(switches[0] if len(switches) == 1 else _button(switches, r"đèn|chiếu sáng|ánh sáng|giật dây"))
    slot = vision_slot(ctx.get("compressed_prompt", ""))
    if snapshot.get("covers"):
        # The step hook passes the visible crops to the metered decision tool.
        return None
    if rejected:
        # Reassess the individual covers once with the new evidence from the lock.
        if not memory.get("excluded_slot") and slot:
            memory["excluded_slot"] = slot
            return {"type": "visual_triage_shelf",
                    "query": f"{memory['request']}\nExclude SLOT_{slot}. The lock rejected that edition.",
                    "reason": "Recheck the other covers against the request."}
        if not slot or slot == memory.get("excluded_slot"):
            return {"type": "done", "reason": "No alternative supported by the cover images."}
    if not slot and not any(r["role"] == "img" and re.search(r"vị trí \d$", r["name"]) for r in refs):
        return None
    if not slot:
        return {"type": "visual_triage_shelf", "query": memory["request"],
                "reason": "Compare the covers against the librarian's description."}
    img = next((r for r in refs if r["role"] == "img" and r["name"].endswith(f"vị trí {slot}")), None)
    if img and img.get("bbox"):
        buttons = [r for r in refs if r["role"] == "button" and r.get("bbox") == img["bbox"]]
        if len(buttons) == 1:
            return _act(buttons[0])
    return _act(_button(refs, rf"(?:vị trí|số|ô|#)\s*{slot}$"))


def _year_rule(record: str, policy: str) -> tuple[str, str] | None:
    if re.search(r"ngoại lệ|ưu tiên|trừ khi|bỏ qua năm|không xét năm", policy, re.I):
        return None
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
        return _act(close or _panel(refs, "dossier"))
    if not memory.get("policy"):
        return _act(close or _panel(refs, "rules"))
    boxes = {field_for(r): r for r in refs if r["role"] == "combobox"}
    if not boxes:
        return _act(close or _panel(refs, "terminal"))
    filled = ctx.get("form_values", {})
    repair = memory.get("repair_pair")
    if repair:
        for field, value in zip(("package", "cabinet"), repair):
            control = boxes.get(field, {})
            if control.get("selected", filled.get(field)) != value:
                return _act(control, value)
        memory.pop("repair_pair", None)
    if not filled.get("package") or not filled.get("cabinet"):
        pair = _year_rule(memory["record"], memory["policy"])
        if pair and not memory.get("rejected_pairs"):
            if not filled.get("package"):
                return _act(boxes.get("package"), pair[0])
            if filled["package"] == pair[0]:
                return _act(boxes.get("cabinet"), pair[1])
        return None
    if [filled["package"], filled["cabinet"]] in memory.get("rejected_pairs", []):
        return None
    confirms = [r for r in refs if r["role"] == "button"
                and r.get("region") not in ("Căn phòng", "", None)
                and not r["name"].startswith("Cất lại") and not cancels(r)]
    return _act(confirms[0]) if len(confirms) == 1 else None


def _cashier(refs: list[RefItem], ctx: StepContext, close: RefItem | None) -> dict | None:
    decision = ctx.get("last_submit_decision")
    if decision == "ABORT_ERROR":
        return {"type": "done", "reason": "Payment cannot be reconciled safely."}
    editable = any(r["role"] in ("textbox", "combobox") for r in refs)
    if decision == "PROCEED_TO_OTP" or (decision == "RETRY_SUBMIT_ONCE" and not editable):
        controls = outcome_buttons(refs)
        desired = "proceed" if decision == "PROCEED_TO_OTP" else "pay"
        matches = [r for r in controls if field_for(r) == desired]
        if len(matches) == 1:
            return _act(matches[0], field=desired)
        return None
    expected = payment_values(ctx["memory"])
    if "receiver" not in expected or "amount" not in expected:
        if close and active_panel(refs) == "wallet":
            return {"type": "done", "reason": "No unique deposit amount and recipient in the wallet."}
        return _act(close or _panel(refs, "wallet"))
    fields = {field_for(r): r for r in refs if r["role"] in ("combobox", "textbox", "checkbox")}
    if not fields:
        return _act(close or _panel(refs, "cashier"))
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
    return _act(_button(refs, ".", "^Biểu mẫu đặt cọc$") or _button(refs, "^Thanh toán cọc"), field="pay")


def outcome_buttons(refs: list[RefItem]) -> list[RefItem]:
    return [r for r in refs if r["role"] == "button" and not r["name"].startswith("Cất lại")
            and (r.get("region") != "Căn phòng" or field_for(r) in ("pay", "proceed"))
            and not r.get("controls") and not cancels(r)]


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
