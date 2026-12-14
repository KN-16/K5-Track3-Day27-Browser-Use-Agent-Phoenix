"""Observe, act, and replan when a browser operation does not change the evidence."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.agent.decisions import decide_cover, decide_login, decide_policy, decide_receipt
from harness.agent.helpers import cancels, field_for, panel_for
from harness.agent.steps import _act, next_step, vision_slot
from harness.runtime.types import Snapshot, StepContext


def _state(snapshot: Snapshot, ctx: StepContext) -> str:
    memory = ctx["memory"]
    fields = {k: v for k, v in ctx.get("form_values", {}).items() if k not in ("otp_code", "password")}
    controls = [(r.get("fingerprint") or r.get("name"), r.get("checked"), r.get("selected"))
                for r in snapshot.get("refs", [])]
    wheels = re.findall(r'status "Bánh số \d+":\s*"?(\d)', snapshot.get("ax_tree", ""))
    return str((controls, wheels, fields, ctx.get("submit_count"), snapshot.get("alerts"),
                vision_slot(ctx.get("compressed_prompt", "")), len(memory.get("rejected_stamps", [])),
                len(memory.get("rejected_pairs", [])),
                list(memory.get("verified_facts", {})), bool(memory.get("record")),
                bool(memory.get("policy")), bool(memory.get("request"))))


def _key(action: dict, refs: dict) -> str:
    ref = refs.get(action.get("ref"), {})
    return str((action["type"], ref.get("fingerprint") or ref.get("name"),
                action.get("value") if action["type"] == "select_ref" else ""))


def _chat(refs: dict, route: Mapping, ctx: StepContext, tools: Mapping, blocked: list, limit: int) -> dict | None:
    context = route.get("context_id")
    prompt = ctx.get("compressed_prompt", "")
    if blocked:
        prompt += f"\nThe following actions made no progress. Choose another control: {blocked}."
    for _ in range(limit):
        if ctx["memory"].get("planner_calls", 0) >= 8:
            break
        ctx["memory"]["planner_calls"] = ctx["memory"].get("planner_calls", 0) + 1
        response = tools["call_chat"](
            system_prompt=tools["compose_system_prompt"](context), user_text=prompt,
            model=route.get("model", ""), reasoning_effort=route.get("reasoning_effort", "none"),
            max_output_tokens=route.get("max_output_tokens"), temperature=route.get("temperature"),
            send_image=False,
        )
        parsed = response.get("parsed")
        if isinstance(parsed, Mapping):
            kind = parsed.get("type")
            if kind in ("wait", "done") and _key(parsed, refs) not in blocked:
                return dict(parsed)
            target = refs.get(str(parsed.get("ref")))
            if target and not cancels(target) and target["role"] in ("button", "combobox", "checkbox", "textbox"):
                field = field_for(target)
                value = str(parsed.get("value") or "")
                if kind == "fill_ref" and context == "tien_sanh" and not field:
                    for key, source in (("member_id", "member_id"), ("booking", "booking_code")):
                        if value and value == ctx.get("trusted", {}).get(source):
                            field = key
                action = _act(target, value, field)
                modal = any(r.get("in_dialog") for r in refs.values())
                if (action and action["type"] == kind and _key(action, refs) not in blocked
                        and (kind != "fill_ref" or field) and (not modal or target.get("in_dialog"))):
                    return action
        prompt += "\nUse one different, valid JSON action with a current ref and exact option label."
    return None


def _reconcile_form(snapshot: Snapshot, ctx: StepContext) -> None:
    memory = ctx["memory"]
    pair = memory.pop("last_confirm", None)
    if pair and (snapshot.get("alerts") or any(r.get("aria_invalid") for r in snapshot["refs"])):
        rejected = memory.setdefault("rejected_pairs", [])
        if pair not in rejected:
            rejected.append(pair)
        memory.pop("policy_line", None)
        memory.pop("repair_pair", None)


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    memory = ctx["memory"]
    memory["steps_used"] = memory.get("steps_used", 1) + 1
    refs = {r["ref"]: r for r in snapshot.get("refs", [])}
    if memory["steps_used"] >= min(60, ctx.get("max_steps", 60)):
        if not any(r.get("autocomplete") == "one-time-code" for r in refs.values()):
            return {"type": "done", "reason": "Run step limit reached."}

    context = route.get("context_id")
    memory["active_context"] = context
    _reconcile_form(snapshot, ctx)
    action = next_step(snapshot, context, ctx)
    if not refs or (action and action["type"] in ("request_handoff", "done")):
        return action

    state = _state(snapshot, ctx)
    attempts = memory.setdefault("attempts", [])
    blocked = [key for previous, key in attempts if previous == state]
    calls = 0

    def decide(**kwargs):
        nonlocal calls
        calls += 1
        return llm_tools["call_decision"](**kwargs)

    if not action and "call_decision" in llm_tools:
        if context == "tien_sanh":
            action = decide_login(list(refs.values()), ctx, decide)
        elif context == "muc_luc":
            action = decide_cover(snapshot, memory, decide)
        elif context == "khi_ap":
            action = decide_policy(list(refs.values()), ctx, decide)
        elif context == "thu_ngan":
            action = decide_receipt(list(refs.values()), ctx, decide)
    if action and _key(action, refs) in blocked and ctx.get("last_error_code") != "STALE_REF":
        action = None
    if not action:
        # Observe an unfamiliar, unopened panel before delegating navigation.
        unknown = [r for r in refs.values() if r.get("controls") and not panel_for(r)
                   and r["name"] not in memory.get("visited", []) and _key(_act(r), refs) not in blocked]
        if unknown and not any(r.get("in_dialog") or r["name"].startswith("Cất lại:") for r in refs.values()):
            action = _act(unknown[0])
        else:
            action = _chat(refs, route, ctx, llm_tools, blocked, min(2, 3 - calls))
    if not action:
        return {"type": "done", "reason": "No new grounded action."}

    target = refs.get(action.get("ref"), {})
    if context == "muc_luc" and target.get("bbox") and any(
            r["role"] == "img" and r.get("bbox") == target["bbox"] for r in refs.values()):
        memory.setdefault("seen_covers", []).append(target["fingerprint"])
    if context == "khi_ap" and action["type"] == "click_ref" and target.get("region") != "Căn phòng":
        filled = ctx.get("form_values", {})
        if filled.get("package") and filled.get("cabinet") and not target["name"].startswith("Cất lại"):
            memory["last_confirm"] = [filled["package"], filled["cabinet"]]
    attempts.append([state, _key(action, refs)])
    del attempts[:-18]
    return action
