"""Route by controls, independent of room order."""
from __future__ import annotations

import re

from harness.agent.helpers import field_for, panel_for
from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    refs = snapshot.get("refs", [])
    panels = {panel_for(r) for r in refs}
    fields = {field_for(r) for r in refs}
    names = "\n".join(r["name"] for r in refs if not re.match(r"^(Cửa|Cổng) ", r["name"]))
    shelf = sum(r["role"] == "img" for r in refs) >= 2
    if "password" in fields or "kiosk" in panels:
        context = "tien_sanh"
    elif shelf or panels & {"slip", "drawer", "lock"} or re.search(r"bánh số|kéo ngăn|^đèn ", names, re.I):
        context = "muc_luc"
    elif panels & {"wallet", "cashier", "ledger"} or fields & {"otp_code", "artifact_stamp", "receiver", "pay"}:
        context = "thu_ngan"
    elif panels & {"dossier", "rules", "terminal"} or fields & {"package", "cabinet"}:
        context = "khi_ap"
    else:
        context = ctx.get("memory", {}).get("active_context", "tien_sanh")
    return {
        "model": cheapest_chat_model(),
        "reasoning_effort": "low" if ctx.get("consecutive_failures", 0) >= 2 else "none",
        "temperature": 0, "max_output_tokens": 256,
        "send_image": shelf, "use_visual_decision": shelf, "context_id": context,
        "subgoal": context, "reason": "Use structured vision only for an image gallery.",
    }
