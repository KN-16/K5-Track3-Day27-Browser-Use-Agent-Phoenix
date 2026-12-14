"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Chạy kịch bản Playwright cố định ($0, < 1s) trên biểu mẫu tĩnh Tiền Sảnh; nhường cho Agent khi DOM biến đổi."""
    required_selectors = ("#member-id", "#member-password", "#booking-ref", "#btn-checkin-submit")

    try:
        already_visible = all(
            page.locator(sel).count() == 1 and page.locator(sel).is_visible()
            for sel in required_selectors
        )
        if not already_visible:
            kiosk_btn = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
            if kiosk_btn.count() == 1:
                kiosk_btn.click(timeout=2000)
            else:
                alt_btn = page.get_by_role("button", name=re.compile(r"trạm\s*kiểm\s*thẻ", re.I))
                if alt_btn.count() == 1:
                    alt_btn.click(timeout=2000)

        for sel in required_selectors:
            loc = page.locator(sel)
            if loc.count() != 1 or not loc.is_visible():
                return {
                    "ok": False,
                    "passed": False,
                    "error_code": "NOT_FOUND",
                    "fallback_to_agent": True,
                    "detail": f"Biểu mẫu không khớp selector tĩnh ({sel}) → chuyển sang vòng lặp Agent.",
                }

        page.fill("#member-id", str(credentials["member_id"]), timeout=2000)
        page.fill("#member-password", str(credentials["password"]), timeout=2000)
        page.fill("#booking-ref", str(credentials["booking_code"]), timeout=2000)
        page.click("#btn-checkin-submit", timeout=2000)
        return {
            "ok": True,
            "passed": True,
            "error_code": "OK",
            "fallback_to_agent": True,
            "detail": "Hoàn tất Tiền Sảnh bằng kịch bản Playwright $0.",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "passed": False,
            "error_code": "EXEC_ERROR",
            "fallback_to_agent": True,
            "detail": f"Lỗi kịch bản tĩnh ({type(exc).__name__}) → chuyển sang vòng lặp Agent.",
        }
