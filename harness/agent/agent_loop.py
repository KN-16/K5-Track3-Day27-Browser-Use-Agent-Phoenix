"""Prefer one grounded browser action. Ask for a plan only when evidence is ambiguous."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.agent.evidence import field_for
from harness.agent.steps import next_step
from harness.runtime.types import Snapshot, StepContext


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    # The runner starts a fresh room counter. Count the initial script once across the run.
    memory = ctx.get("memory", {})
    memory["steps_used"] = memory.get("steps_used", 1) + 1
    if memory["steps_used"] >= min(60, ctx.get("max_steps", 60)):
        if not any(r.get("autocomplete") == "one-time-code" for r in snapshot.get("refs", [])):
            return {"type": "done", "reason": "Run step limit reached."}
    context = route.get("context_id")
    action = next_step(snapshot, context, ctx)
    if action is not None:
        return action

    system = llm_tools["compose_system_prompt"](context)
    prompt = ctx.get("compressed_prompt", "")
    refs = {r["ref"]: r for r in snapshot.get("refs", [])}
    if context == "khi_ap":
        field = "cabinet" if ctx.get("form_values", {}).get("package") else "package"
        controls = {k: v for k, v in refs.items() if field_for(v) == field}
        if len(controls) == 1:
            refs = controls
            target = next(iter(controls.values()))
            prompt += (f"\nChoose only {target['name']} with select_ref {target['ref']}. "
                       f"Match the record to the posted policy. Allowed labels: {target['options']}.")
    for _ in range(2):
        response = llm_tools["call_chat"](
            system_prompt=system, user_text=prompt, model=route.get("model", ""),
            reasoning_effort=route.get("reasoning_effort", "none"),
            max_output_tokens=route.get("max_output_tokens"), temperature=route.get("temperature"),
            send_image=False,
        )
        parsed = response.get("parsed") or {}
        if isinstance(parsed, Mapping):
            kind = parsed.get("type")
            if kind in ("wait", "done"):
                return dict(parsed)
            if kind == "visual_triage_shelf" and route.get("use_visual_decision") and parsed.get("query"):
                return dict(parsed)
            target = refs.get(str(parsed.get("ref")))
            roles = {"click_ref": "button", "fill_ref": "textbox", "select_ref": "combobox", "check_ref": "checkbox"}
            if target and roles.get(kind) == target["role"]:
                if kind != "select_ref" or parsed.get("value") in target.get("options", []):
                    return {"type": kind, "ref": target["ref"], "region": target.get("region", ""),
                            "field": field_for(target), "value": str(parsed.get("value") or ""),
                            "reason": "Plan from current evidence"}
        prompt += "\nUse one valid JSON action with a current ref and exact option label."
    return {"type": "done", "reason": "No valid grounded action after two attempts."}
