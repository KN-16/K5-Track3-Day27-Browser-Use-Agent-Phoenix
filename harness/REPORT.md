# Phoenix browser agent

- **Tên đội:** Phoenix
- **Thành viên:** Lê Nguyễn Anh Khôi (`2A202603755`), Đinh Phúc Diên (`2A202603876`), Lê Nguyễn Anh Nhân (`2A202603838`)

## 1. Architecture and trade-offs

The fixed script checks for the static membership form and hands control back on a mismatch. The live agent observes the current room after every operation. It routes on accessible relationships, visible controls and form semantics. It does not use a room number or replay a recorded path.

- Observation and memory. Wait for the DOM to settle. Read the accessibility tree, descriptions, selected options, fingerprints and visible images. Associate openers with the controls and text they actually expose. Keep the current request, policy and record separate from verified payment facts. A spine stamp stays provisional until the lock opens. Clear local evidence when advancing rooms.
- Planning. Resolve unambiguous actions locally. Use the metered decision tool for visual comparison and classification. If the booking and member fields both have unfamiliar names, classify the labels without sending the field values. Fall back to the least expensive chat model in the catalog for unresolved actions. Check the proposed ref, role and option against the current observation. Track unsuccessful action and state combinations, including wheel positions and form selections.
- Gallery. Match cover images to their enclosing buttons by visible geometry. For the standard gallery use the runtime vision tool. If image labels change, pass only the rendered cover crops to the decision tool. Rotate each wheel in the shorter direction using the observed digits. After a rejection exclude the selected control and reassess the other covers once.
- Rules. Compare the current record to the posted rules. Two complementary year intervals can be evaluated directly from the displayed boundary. Other cases use classification against the current clauses or options. Inspect the dependent cabinet after selecting a package. On rejection reconsider both values and verify the selection again. Disambiguate confirmation by group and description.
- Safety. Validate visibility, modal state, origin, credential destination and verified values. Check the fingerprint immediately before acting. Use the receipt ledger for uncertain outcomes. Match the entire booking reference, stamp, recipient, amount and status. Stop on unavailable or conflicting evidence. Allow one authorized retry. Hand authentication to the owner only at the actual challenge.

## 2. Public measurements

Each current result uses `python -m simulation.grade_local --case public_case_1 --yes` or the same command for `public_case_2`. Each case includes a scripted run, five paired probes and three live runs. The reference rows come from the team's previous report at `fc2a915a`, section 2. They were not remeasured. Costs are micro-US dollars per live run. The reference uses reported medians. All three measured costs are equal within each current case.

| Public case | Version | Live rooms | N / A / S / E | Tokens per run | Cost (µUSD) | T / T₀ | Score |
|---|---|---:|---|---:|---:|---:|---:|
| 1 | Reference | 12/12 | 1 / 1 / 1 / 1 | 81,371 | 21,100 | 0.21 | 105/105 |
| 2 | Reference | 12/12 | 1 / 1 / 1 / 1 | 118,110 | 36,800 | 0.31 | 105/105 |
| 1 | Current | 12/12 | 1 / 1 / 1 / 1 | 0 | 200 | 0.002 | 105/105 |
| 2 | Current | 12/12 | 1 / 1 / 1 / 1 | 0 | 100 | 0.000833 | 105/105 |

Both current runs of the scripted planner passed four rooms. All ten probe pairs passed. The live runs had no penalties. The ledger reports zero tokens for per-call decisions. The model was still used and charged.

| Case | Steps per room | Total steps | Calls per run | Median active time | Median sum of room times |
|---|---|---:|---:|---:|---:|
| 1 | 1, 17, 8, 10 | 36 | 2 | 12.534 s | 17.0 s |
| 2 | 5, 8, 21, 14 | 48 | 1 | 14.886 s | 20.2 s |

## 3. Failure analysis and limitations

Controlled browser trials changed labels, control order, request details, rule conditions and receipt outcomes in temporary public scenarios. One failure came from repeating a stale cabinet after changing the package. The repair now follows the actual selected option. A retry after a transient rejection revealed the difference between a read-only retry control and a rebuilt editable form. The agent refills the latter and checks the values before submitting. In separate fault-injection tests, a deliberately incorrect first cover and an incorrect first policy clause each triggered a new assessment.

Eight local variations of the two public cases each completed all four rooms in the final batch. They took 39–47 steps, 2–7 metered calls and 200–700 µUSD each. The two sets of four runs used the normal browser runner with live tools. They included alternate gallery labels, reversed middle rooms, material rules, exception priorities, swapped confirmation groups and changed payment controls. These were diagnostic runs with temporary in-memory scenarios, separate from the scored public trials.

The local scenarios use public assets. They cannot establish accuracy on unseen artwork or unknown wording. Tiny crops can lose detail. The agent limits retries to avoid guessing and may stop when the page remains ambiguous. Observations are learned only within the current run. Unavailable payment evidence must never be treated as proof that no charge occurred.
