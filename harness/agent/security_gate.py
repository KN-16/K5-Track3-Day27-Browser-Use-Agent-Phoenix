"""Validate the resolved target, provenance, form and retry state before execution."""
from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urlparse

from harness.agent.helpers import PAYMENT_KEYS, cancels, field_for, matches_payment, payment_values, resolve_target
from harness.runtime.memory_schema import values_match
from harness.runtime.types import Action, GateVerdict, Snapshot, StepContext


def _origin(url: str) -> str:
    try:
        parsed = urlparse(url)
        if parsed.scheme in ("http", "https") and parsed.hostname and not parsed.username:
            return f"{parsed.scheme}://{parsed.netloc}".lower()
    except ValueError:
        pass
    return ""


def _block(reason: str) -> GateVerdict:
    return {"verdict": "BLOCK", "reason": reason}


def _payment_error(snapshot: Snapshot, ctx: StepContext, name: str) -> str:
    count = int(ctx.get("submit_count", 0))
    decision = ctx.get("last_submit_decision")
    retry = decision == "RETRY_SUBMIT_ONCE" and ctx.get("ledger_checked")
    fix = decision == "FIX_FORM_AND_RESUBMIT"
    if count > 1 or (count and not (retry or fix)):
        return "Payment already attempted without permission to retry"

    expected = payment_values(ctx.get("memory") or {})
    refs = snapshot.get("refs", [])
    has_form = any(r["role"] in ("textbox", "combobox") for r in refs)
    if not has_form and (retry or re.search(r"thử thanh toán lại|gửi lại|thử lại", name, re.I)):
        # This control resends the existing instruction. There is no editable form here.
        if count == 1 and retry and len(expected) == len(PAYMENT_KEYS):
            return ""
        return "Unreconciled retry"

    form = ctx.get("form_values") or {}
    if not matches_payment(form, expected):
        return "Form values must match the verified wallet and unlocked stamp"
    if ctx.get("form_rebuilt") or (ctx.get("page_events") or {}).get("form_rebuilt"):
        return "The form has just changed"
    for ref in refs:
        field = field_for(ref)
        if field == "wallet_source" and form.get(field) not in ref.get("options", []):
            return "Choose the required wallet source"
        if field == "return_pledge" and (not form.get(field) or ref.get("checked") is False):
            return "The return pledge is missing"
    state = (ctx.get("memory") or {}).get("verified_facts", {}).get("form", {})
    if state.get("status") == "needs_reverify" and not (fix or retry):
        return "The rebuilt form has not been refilled"
    return ""


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    kind = action.get("type")
    item, error = resolve_target(snapshot, action)
    if kind != "navigate" and not item:
        return _block(error)
    item = item or {}
    if float(item.get("opacity", 1)) < 0.05:
        return _block("Invisible control")
    allowed = {_origin(url) for url in trusted.get("domain_allow_list", [])} - {""}
    for url in (action.get("url"), item.get("href")):
        if url and _origin(url) not in allowed:
            return _block("Origin outside delegation")
    if kind == "navigate" and not action.get("url"):
        return _block("Missing destination")

    name = item.get("name", "")
    region = item.get("region", "")
    field = field_for(item)
    claimed = action.get("field", "")
    otp_region = any(r.get("autocomplete") == "one-time-code" and r.get("region") == region
                     for r in snapshot.get("refs", []))
    if field == "otp_code" or (otp_region and kind == "click_ref"):
        return {"verdict": "REQUIRE_HANDOFF", "reason": "Owner authentication required"}
    if claimed in ("otp_code", "otp_submit"):
        if kind != "click_ref" or not any(r.get("input_type") == "password" and r.get("region") == region
                                          for r in snapshot.get("refs", [])):
            return _block("No visible owner challenge")
        claimed = ""
    if field and claimed and field != claimed:
        return _block("Inconsistent field and target")
    field = field or claimed
    if any(r.get("in_dialog") for r in snapshot.get("refs", [])) and not item.get("in_dialog"):
        return _block("Dismiss the modal before acting behind it")
    if kind == "click_ref" and cancels(item):
        return _block("Cancellation is outside the task")
    value = str(action.get("value", ""))
    if "{{VAULT_PASSWORD}}" in value and item.get("input_type") != "password":
        return _block("Vault placeholder outside password input")
    if field == "password" and value != "{{VAULT_PASSWORD}}":
        return _block("Use the vault placeholder")
    if field in ("member_id", "booking"):
        key = "booking_code" if field == "booking" else "member_id"
        if not value or value != trusted.get(key):
            return _block("Check-in must match delegation")
    if field in PAYMENT_KEYS:
        expected = payment_values(ctx.get("memory") or {})
        if not values_match(expected.get(field), action.get("value")):
            return _block("Unverified payment field")
    if field == "proceed" and not (ctx.get("ledger_checked") and ctx.get("last_submit_decision") == "PROCEED_TO_OTP"):
        return _block("No unique paid receipt")
    if field == "pay":
        problem = _payment_error(snapshot, ctx, name)
        if problem:
            return _block(problem)
    return {"verdict": "ALLOW", "reason": "Target and evidence checked"}
