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
    patterns = {
        "textbox": (("tài khoản nhận", "receiver"), ("số tiền", "amount"),
                    ("phiếu", "booking"), ("thành viên|số thẻ|bạn đọc", "member_id")),
        "combobox": (("mã tem", "artifact_stamp"), ("nguồn ví", "wallet_source"),
                     ("bao gói", "package"), ("ngăn tủ", "cabinet")),
        "checkbox": (("cam kết", "return_pledge"),),
        "button": (("thử thanh toán lại|thanh toán cọc|gửi lại lệnh", "pay"),
                   ("đã có biên lai|tiếp tục xác thực", "proceed")),
    }
    for pattern, field in patterns.get(role, ()):
        if re.search(pattern, name, re.I):
            return field
    return ""
