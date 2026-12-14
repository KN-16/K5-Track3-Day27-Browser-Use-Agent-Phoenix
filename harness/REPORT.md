# Lab 27 — Browser agent design and measurements

## 1. Architecture and trade-offs

The entry script submits only when all four static controls are unique and visible. A changed form goes to the agent, which matches labels and uses the vault placeholder. Each subsequent step resolves a single visible control. The observer waits for pending changes and filters transparent or disabled elements. Both the gate and executor resolve duplicates by fieldset legend, and the executor checks the live fingerprint.

The agent reads the current request, drawer digit, record and posted policy. It asks `gemini-decision-1` to match the six covers, then reads the chosen spine. The stamp stays provisional until explicit confirmation or a room transition following an accepted unlock action. Each wheel turns in the shorter direction using its current accessibility status. After a rejection, the agent asks the same vision tool to reassess the individual covers once, excluding the rejected slot. A shared counter includes the entry script and reserves the last step for owner handoff.

The router selects `gemini-2.5-flash-lite` for ambiguous actions. It sends the applicable procedure, current choices, evidence, form state and recent outcomes. Deterministic steps avoid chat calls. For example, a matched pair of posted year rules yields both selections directly. Other classification criteria go to the chat model one field at a time. This keeps the routine path cheap, with extra latency when labels or rules change.

The cashier checks each value against verified evidence. A rebuilt form requires a fresh set of fields, including any new wallet and pledge controls. An ambiguous response triggers triage and an exact ledger check on booking, stamp, receiver, amount and paid status. Only one matching paid receipt permits proceeding. The gate hands owner verification back to the user.

## 2. Public measurements

The unmodified starter ran with `simulation.grade_local --scripted-only-smoke`. The live benchmark used `simulation.grade_local --case public_case_1 --yes` and the equivalent command for case 2, each with one scripted run, five sample pairs and three live runs. The local grader simulated the owner only after handoff.

| Case | Version | Scripted rooms | Pairs | Live rooms | N / A / S / E | Ledger tokens per run | Standard cost per run (µUSD) | T / T₀ | Local score |
|---|---|---:|---:|---:|---|---:|---:|---:|---:|
| 1 | Starter smoke | 1/4 | 0/5 | — | 0.13 / — / — / — | — | — | — | — |
| 2 | Starter smoke | 1/4 | 0/5 | — | 0.13 / — / — / — | — | — | — | — |
| 1 | Live | 4/4 | 5/5 | 12/12 | 1 / 1 / 1 / 1 | 0 | 200 | 0.20% | 105/105 |
| 2 | Live | 4/4 | 5/5 | 12/12 | 1 / 1 / 1 / 1 | 0 | 100 | 0.0833% | 105/105 |

The ledger recorded only per-call decisions in these six runs. Zero reported tokens does not imply free inference. Case 1 used two decisions per run and case 2 used one. Neither case incurred a penalty. The local score includes the simulated official bonus. Hidden trial scores are capped at 100.

| Case | Steps per run by room, in play order | AI calls per run | Median active time | Median total room time |
|---|---|---:|---:|---:|
| 1 | 1 + 17 + 8 + 10 = 36 | 2 | 10.309 s | 14.3 s |
| 2 | 5 + 8 + 21 + 14 = 48 | 1 | 12.502 s | 16.9 s |

Each median uses three local live runs of the final implementation. Active time comes from `agent_active_ms` in the run summary. Total room time sums the four room durations per run before taking the median. Step counts include the initial script. The six scored runs cost 900 µUSD in total at the lab's standard rates, excluding separate experiments and preflight checks.

## 3. Trace analysis and limits

The case 1 starter trace recorded `BLIND_VISUAL_PICK`, `M2_CANCEL_CONFIRM` and `M3_V_DUP`. In the cashier sequence, a connection alert prompted a second charge without checking the ledger. After the fix, `M3_OUTCOME_AMBIGUOUS` led to `M3_PROCEED_LEDGER_OK` and the gate returned `REQUIRE_HANDOFF`. Case 2 produced `M3_OUTCOME_FIXABLE`, followed by a full refill, a single resubmission and handoff. These events are visible with `harness.runtime.inspect_run` on the corresponding local run directories.

In a separate browser test, I simulated one wrong first choice on each public shelf. Both locks opened after one additional live visual decision. This tests the recovery path in isolation. Extra wheel turns can still exhaust the remaining step budget.

A real payment service could delay posting a receipt. A missing row in a single read would then be insufficient evidence to resend safely. A production integration would need an idempotency key and a final settlement check. The public results also leave unseen cover sets, policy wording and the hidden case unmeasured.
