"""Route by controls, independent of room order."""
from __future__ import annotations

import re

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    refs = snapshot.get("refs", [])
    names = "\n".join(r["name"] for r in refs)
    shelf = sum(r["role"] == "img" for r in refs) >= 2
    if shelf or re.search(r"tờ dặn|ngăn thẻ|bánh số|hộp (khoá|khóa)", names, re.I):
        context = "muc_luc"
    elif re.search(r"hồ sơ|quy chế|bao gói|ngăn tủ|trạm điều khiển", names, re.I):
        context = "khi_ap"
    elif any(r.get("autocomplete") == "one-time-code" for r in refs) or re.search(
        r"khay ví|ví thành viên|thu ngân|đặt cọc|thanh toán|mã tem|biên lai|tài khoản nhận", names, re.I
    ):
        context = "thu_ngan"
    else:
        context = "tien_sanh"
    return {
        "model": cheapest_chat_model(),
        "reasoning_effort": "low" if ctx.get("consecutive_failures", 0) >= 2 else "none",
        "temperature": 0, "max_output_tokens": 256,
        "send_image": shelf, "use_visual_decision": shelf, "context_id": context,
        "subgoal": context, "reason": "Use structured vision only for an image gallery.",
    }
