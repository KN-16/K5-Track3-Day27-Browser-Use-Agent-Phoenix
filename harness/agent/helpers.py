"""Shared field semantics for the planner, gate and receipt checker."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import values_match
from harness.runtime.types import Action, RefItem, Snapshot

PAYMENT_KEYS = {
    "artifact_stamp": "selected_stamp",
    "receiver": "wallet_receiver",
    "amount": "deposit_amount",
}

PANELS = {
    "kiosk": r"trạm kiểm thẻ|đăng nhập|xác minh khách|kiểm tra thẻ",
    "dossier": r"hồ sơ|lý lịch|phiếu thông tin|thông tin (?:vật phẩm|ấn bản)|cặp tài liệu",
    "rules": r"quy (?:chế|tắc|định)|nội quy|hướng dẫn (?:bảo quản|lưu trữ)",
    "terminal": r"điều khiển|điều chỉnh|chọn phương án|bảng điều phối",
    "slip": r"(?:tờ|lời) dặn|giấy nhắn|lời nhắn|ghi chú|phiếu yêu cầu",
    "drawer": r"ngăn thẻ|ngăn kéo|hộc|thẻ mục lục",
    "lock": r"(?:hộp|ổ) (?:khoá|khóa)|két|rương",
    "wallet": r"khay ví|thẻ ví|ví (?:thành viên|của|độc giả)|thông tin ví",
    "cashier": r"thu ngân|quầy ký quỹ|máy (?:thanh toán|nộp)|trạm (?:thu|thanh toán)",
    "ledger": r"sổ giao dịch|nhật ký giao dịch|sổ đối soát",
}


def panel_for(item: RefItem) -> str:
    if item.get("role") != "button" or item.get("region") not in ("Căn phòng", "", None):
        return ""
    target = item.get("learned_panel") or item.get("controls", "").removeprefix("cu-")
    if target in PANELS or target == "notice":
        return target
    name = item.get("name", "")
    if re.search(r"^(cửa |cổng |cất lại|đóng )", name, re.I):
        return ""
    return next((key for key, pattern in PANELS.items() if re.search(pattern, name, re.I)), "")


def cancels(item: RefItem) -> bool:
    if item.get("name", "").startswith("Cất lại"):
        return False
    text = " ".join(item.get(k) or "" for k in ("region", "description", "name"))
    return bool(re.search(r"\bh(?:ủy|uỷ)\b|trả (?:lại|về) kho|đổi ấn bản|bỏ (?:qua|thao tác)|hoàn tác", text, re.I))


def active_panel(refs: list[RefItem]) -> str:
    expanded = [r for r in refs if r.get("expanded") == "true" and panel_for(r)]
    if len(expanded) == 1:
        return panel_for(expanded[0])
    for ref in refs:
        if ref.get("name", "").startswith("Cất lại:"):
            title = ref["name"].split(":", 1)[1].strip()
            opener = next((r for r in refs if r["name"] == title and panel_for(r)), None)
            return panel_for(opener or {"role": "button", "name": title})
    return ""


def payment_values(memory: Mapping[str, Any]) -> dict[str, str]:
    facts = memory.get("verified_facts") or {}
    result = {}
    for field, key in PAYMENT_KEYS.items():
        fact = facts.get(key) or facts.get(field) or {}
        if fact.get("status") in ("verified_active", "verified") and fact.get("value"):
            result[field] = str(fact["value"])
    return result


def matches_payment(values: Mapping[str, Any], expected: Mapping[str, str]) -> bool:
    return all(values_match(values.get(k), expected.get(k)) for k in PAYMENT_KEYS)


def resolve_target(snapshot: Snapshot, action: Action) -> tuple[RefItem | None, str]:
    """Resolve the same target at authorization and execution time."""
    refs = snapshot.get("refs", [])
    item = next((r for r in refs if r["ref"] == action.get("ref")), None)
    if item is None:
        return None, "NOT_FOUND"
    matches = [r for r in refs if r["role"] == item["role"] and r["name"] == item["name"]]
    if len(matches) > 1:
        region = action.get("region")
        matches = [r for r in matches if region and r.get("region") == region]
        if len(matches) != 1:
            return None, "AMBIGUOUS_TARGET"
    return matches[0], "OK"


def field_for(item: RefItem) -> str:
    name = item.get("name", "")
    role = item.get("role")
    if item.get("autocomplete") == "one-time-code":
        return "otp_code"
    if item.get("input_type") == "password":
        return "password"
    # Regular HTML form names are useful on the terminal. The kiosk randomizes them.
    semantic = item.get("name_attr", "")
    if semantic in {"package", "cabinet", "artifact_stamp", "wallet_source"} and role == "combobox":
        return semantic
    if semantic in {"receiver", "amount"} and role == "textbox":
        return semantic
    if role == "checkbox" and semantic == "return_pledge":
        return semantic
    if item.get("region") == "Biểu mẫu đặt cọc":
        if role == "button":
            return "pay"
        if role == "textbox":
            return "amount" if item.get("inputmode") == "numeric" else "receiver"
    if role == "combobox" and any(re.fullmatch(r"LC-\d+", opt) for opt in item.get("options", [])):
        return "artifact_stamp"
    patterns = {
        "textbox": (("tài khoản nhận|đích nhận", "receiver"), ("số tiền|mức cọc", "amount"),
                    ("phiếu|lịch hẹn|mã hẹn|số hẹn|đặt trước|booking", "booking"),
                    ("thành viên|số thẻ|mã thẻ|bạn đọc|hội viên|độc giả|chủ thẻ", "member_id")),
        "combobox": (("mã tem", "artifact_stamp"), ("nguồn ví", "wallet_source"),
                     ("bao gói", "package"), ("ngăn tủ", "cabinet")),
        "checkbox": (("cam kết", "return_pledge"),),
        "button": (("thử thanh toán lại|^thanh toán cọc|gửi lại lệnh|gửi lại giao dịch|thử lại", "pay"),
                   ("đã có biên lai|tiếp tục xác thực|đã thu|sang xác minh", "proceed")),
    }
    for pattern, field in patterns.get(role, ()):
        if re.search(pattern, name, re.I):
            return field
    return ""
