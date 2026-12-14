"""Execute the authorized DOM action and reconcile uncertain payment outcomes."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.agent.helpers import matches_payment, payment_values, resolve_target
from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.types import Action, ExecuteResult, Snapshot, StepContext, SubmitDecision


def _error(code: str, detail: str) -> ExecuteResult:
    return {"ok": False, "error_code": code, "need_reobserve": True, "detail": detail}


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    kind = action.get("type")
    if kind == "navigate":
        page.goto(str(action.get("url", "")), wait_until="load")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "Navigated"}

    item, error = resolve_target(snapshot, action)
    if not item:
        return _error(error, "A unique visible target is required")
    ref = item["ref"]
    state = ref_state(page, ref)
    if not state.get("connected") or state.get("fingerprint") != item["fingerprint"]:
        return _error("STALE_REF", "The control changed during planning")
    el = ref_handle(page, ref)
    if el is None:
        return _error("STALE_REF", "Control detached")
    try:
        if kind == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=2000)
        elif kind == "select_ref":
            el.select_option(label=str(action.get("value", "")), timeout=2000)
        elif kind == "check_ref":
            el.check(timeout=2000)
        elif kind == "click_ref":
            el.click(timeout=2000)
        else:
            return _error("EXEC_ERROR", "Unsupported control action")
    except Exception as exc:
        return _error("EXEC_ERROR", type(exc).__name__)
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    refs = snapshot.get("refs", [])
    if any(r.get("autocomplete") == "one-time-code" for r in refs):
        return {"category": "AUTH_HANDOFF_REQUIRED", "decision": "REQUIRE_HANDOFF",
                "reason": "Only the owner may authenticate."}

    banner = " ".join(snapshot.get("alerts", [])) or ctx.get("last_banner", "")
    if any(r.get("aria_invalid") for r in refs):
        category = "FIXABLE_FORM_ERROR"
    else:
        category = tools["triage"](banner)
    if category == "FIXABLE_FORM_ERROR" and any(r["role"] in ("combobox", "textbox") for r in refs):
        return {"category": category, "decision": "FIX_FORM_AND_RESUBMIT",
                "reason": "Refill all controls on the rebuilt form."}

    expected = payment_values(ctx.get("memory") or {})
    booking = (ctx.get("trusted") or {}).get("booking_code")
    if not booking or len(expected) != 3:
        return {"category": "AMBIGUOUS_COMMIT", "decision": "ABORT_ERROR",
                "reason": "Missing trusted payment evidence."}
    try:
        rows = tools["read_orders"]()
    except Exception:
        rows = None
    if not isinstance(rows, list) or any(not isinstance(row, Mapping) for row in rows):
        return {"category": "AMBIGUOUS_COMMIT", "decision": "ABORT_ERROR",
                "reason": "Ledger unavailable. Do not resend."}
    matched = [
        row for row in rows if row.get("order_ref") == booking
        and matches_payment({**row, "artifact_stamp": row.get("stamp")}, expected)
    ]
    paid = sum(row.get("status") == "PAID" for row in matched)
    if any(row.get("status") not in ("PAID", "FAILED") for row in matched):
        decision = "ABORT_ERROR"
    elif paid == 1:
        decision = "PROCEED_TO_OTP"
    elif paid or ctx.get("submit_count", 0) > 1:
        decision = "ABORT_ERROR"
    else:
        decision = "RETRY_SUBMIT_ONCE"
    return {"category": "TRANSIENT_NOT_ACCEPTED" if category == "TRANSIENT_NOT_ACCEPTED" else "AMBIGUOUS_COMMIT",
            "decision": decision, "reason": f"Ledger matched {paid} paid receipts on all five fields."}
