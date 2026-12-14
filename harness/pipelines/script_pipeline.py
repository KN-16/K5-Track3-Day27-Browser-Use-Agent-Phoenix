"""Fast path for the static check-in form."""
from __future__ import annotations

from typing import Any, Mapping


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Use the fixed form only when all four controls are uniquely visible."""
    fallback = {
        "ok": False, "passed": False, "fallback_to_agent": True,
        "error_code": "NOT_FOUND", "detail": "Use the current form labels.",
    }
    kiosk = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
    controls = [page.locator(s) for s in (
        "#member-id", "#member-password", "#booking-ref", "#btn-checkin-submit",
    )]
    try:
        if kiosk.count() == 1 and kiosk.is_visible() and not controls[0].is_visible():
            kiosk.click(timeout=700)
        if any(c.count() != 1 or not c.is_visible() or not c.is_enabled() for c in controls):
            return fallback
        for control, key in zip(controls, ("member_id", "password", "booking_code")):
            control.fill(str(credentials[key]), timeout=700)
        controls[-1].click(timeout=700)
    except Exception:
        return {**fallback, "error_code": "EXEC_ERROR"}
    return {
        "ok": True, "passed": True, "fallback_to_agent": True,
        "error_code": "OK", "detail": "Static check-in submitted.",
    }
