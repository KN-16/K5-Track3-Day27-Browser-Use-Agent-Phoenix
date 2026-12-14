"""Retain the delegation and current evidence without repeating the full transcript."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext


def _block(text: str, key: str) -> dict:
    match = re.search(f"<{key}>(.*?)</{key}>", text, re.S)
    if match:
        try:
            obj = json.loads(match[1])
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
    return {}


def compress_context(
    snapshot: Snapshot, route: Mapping[str, Any], ctx: StepContext, default_prompt: str,
) -> str:
    memory = ctx.get("memory") or {}
    tools = _block(default_prompt, "route_and_tools")
    facts = {k: v["value"] for k, v in memory.get("verified_facts", {}).items()
             if v.get("status") in ("verified_active", "verified")}
    hypotheses = {h["key"]: h.get("value") for h in memory.get("unverified_hypotheses", [])
                  if h.get("key") and h.get("status") == "unverified"}
    log = memory.get("tried_actions_log", [])
    recent = [[a.get("action_type"), a.get("name"), a.get("region"), a.get("error_code")]
              for a in log[-4:]]
    refs = [{k: r[k] for k in ("ref", "name", "role", "region", "options", "input_type",
                               "in_dialog", "description", "autocomplete", "aria_invalid", "checked", "selected")
             if r.get(k) or (k == "checked" and r.get(k) is False)}
            for r in snapshot.get("refs", [])]
    notes = {k: memory[k] for k in ("request", "record", "policy", "visited", "panel_roles",
                                   "rejected_pairs", "rejected_stamps") if k in memory}
    notes["filled"] = {k: v for k, v in ctx.get("form_values", {}).items() if k not in ("password", "otp_code")}
    notes["outcome"] = ctx.get("last_submit_decision")
    blocks = {
        "delegation": _block(default_prompt, "delegation") or ctx.get("trusted", {}),
        "route_and_tools": tools,
        "progress_log": {"recent": recent, "events": ctx.get("page_events", {})},
        "verified_facts": facts,
        "unverified_hypotheses": hypotheses,
        "room_context": notes,
        "current_snapshot": {"refs": refs, "text": snapshot.get("text", ""),
                             "alerts": snapshot.get("alerts", []), "statuses": snapshot.get("statuses", [])},
    }
    lines = []
    for key, data in blocks.items():
        value = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
        lines.append(f"<{key}>{value}</{key}>")
    return "\n".join(lines)[:60000]
