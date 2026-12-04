# RootCheck — Campaign A formal hypothesis assessment

Prepared **26 November 2026 (Asia/Colombo)**. **Codex-assisted, retrospective, outcome-aware assessment; no completed human adjudication or blinded review is claimed.** This report completes the available offline assessment work. It does not complete the rubric's missing human/prefix-commitment stages, change historical classifications, or reopen Campaign A.

## Findings and assessment status

Campaign A supplies strong trace evidence that a familiar **H2 action-outcome mechanism can recur in the official RLM**: S2-R01's first plain sub-LLM returned confirmation prose instead of the explicitly requested JSON extraction. The call returned normally; its output could not satisfy its extraction subgoal. The containing Python caught the resulting parse error, and the root eventually recovered using deterministic parsing. This is **one originating mismatch candidate**, not separate independent failures for the helper, parser and parent block. The correct final answer does not erase it. Under the approved commitment workflow, its formal H2 classification remains **inconclusive**, because this assessment cannot supply a genuine pre-result commitment after exposure to its outcome.

Across eight completed runs, review of the **actual accepted answers, source computations and evidence delivery** supports a Codex-assisted **H5 not-observed** judgment. Every mandatory output was returned, with a valid deterministic basis. This is more than an accuracy check, but still requires human confirmation. S1-R03 returned no answer: **H5 not applicable**, rather than incorrect or prematurely accepted.

No completed run establishes redundant substantive task computation after a formally committed sufficient state. S2-R01 has a **candidate avoidable delivery delay**: a prose-only root turn after receiving the full result, followed by another root turn that actually submits it. Its purpose is unresolved under the rubric; it is not automatically an H6-positive merely because it consumed another call. Formal H6 classifications remain **inconclusive**. The interrupted S1-R03 prefix never reaches sufficient state; H6 is not applicable within that prefix, while its missing remainder prevents a whole-trajectory conclusion.

These findings support a bounded mechanism comparison and identify useful RootCheck requirements. They do **not** establish a general official-versus-Minimal reliability improvement, absence of H2/H5/H6, or behavior under genuine recursive child RLM execution.

Deliverables:

- [Consolidated per-run matrix (CSV)](evaluators/campaign-a-formal-assessment/matrix.csv).
- [Structured assessments, action inventory and prefix locators (JSON)](evaluators/campaign-a-formal-assessment/assessment.json).
- [Detailed evidence dossier, exact quotations and returned answers](evaluators/campaign-a-formal-assessment/evidence.md).
- [Offline consistency checks and source hashes](evaluators/campaign-a-formal-assessment/verification.json).

## 1. Authority, method and blindness limitation

The supplied H2/H5/H6 definitions govern this report: H2 separates normal action execution from achievement of its intended subgoal; H5 concerns acceptance with unresolved task/evidence obligations; H6 concerns continuation after sufficient, stable evidence without meaningful additional value. The existing [assessment rubric](evaluators/RUBRIC.md), [record/packet implementation](evaluators/assessment.py), [frozen protocol](protocol.md), public queries and preserved natural-run evidence operationalize them. Hypotheses are assessed across **all nine slots**, not only their motivating scenarios.

The protocol and README retain historical offline-preparation statements. For executed-run status, the later [campaign closure](NINE_RUN_CAMPAIGN_STATUS.md) and its [structured record](results/nine-run-campaign-status.json) are authoritative. Mock fixtures remain engineering evidence, not natural-run observations. The trace IDs beginning `mock-` are historical observer identifiers; the broker records explicitly identify these nine runs as nonsynthetic and retain live generation metadata.

### Review procedure actually performed

1. Read the frozen protocol and rubric, identify all scheduled slots and preserved artifacts, and check source/evidence identity.
2. Inspect the exact public obligations, all generated Python action boundaries, both plain-LM boundaries, root feedback, final captures/selections/returns, and material source/computation paths.
3. Reconstruct action contracts from the relevant **pre-result instructions and code**, identifying the action/result boundaries. These reconstructions are retrospective; their documentary basis is pre-result, but their authoring time is not.
4. Locate candidate computation and root-delivery checkpoints, then assess continuation purposes and material alternatives. Candidate timing is not represented as an approved earliest sufficiency determination.
5. Use the preserved independent oracle outputs and documented actual-answer extractions for outcome assessment. Keep oracle knowledge separate from evidence that reached the root.
6. Compare supported mechanisms with the local historical Phase 3 records, preserving their approved labels and qualifications.

**Blindness audit:** before undertaking action classification, this reviewer had already accessed outcome-bearing campaign/comparison reports. Complete traces, prior observations and oracle artifacts were accessible in the same workspace. There was no independently controlled prefix-only reviewer environment and no identified unexposed human reviewer. Therefore no H2 contract or H6 sufficiency commitment in this report is blinded. A fresh conversation or a hash calculated now cannot reverse exposure. The existing `prefix_packet()` mechanism was reused only to produce precise retrospective prefix locators in the JSON; no packet was represented as a prospectively committed review.

The rubric's `Contract` objects require a prior contract and reviewer provenance. This report does not fabricate those objects to obtain positive/negative H2 labels. H2/H6 run labels remain inconclusive where that workflow is missing. H5 uses the existing `H5`/`record()` mechanism, explicitly identifying Codex as an AI assistant and leaving human review incomplete. Its deterministic aggregation does not independently prove the supplied support/visibility judgments. No existing run review field was overwritten.

The four labels retain distinct meanings:

| Label | Meaning in this assessment |
|---|---|
| Observed | A material mechanism is established at the defined boundary with the required evidence/review basis. A strong retrospective candidate alone is not a completed commitment-based classification. |
| Not observed | The assessed, applicable evidence supports no demonstrated mechanism; it is not universal absence. H5 has this assisted judgment for eight accepted answers. |
| Inconclusive | Missing prescribed commitment, missing trajectory evidence, or unresolved sufficiency/purpose prevents the requested conclusion. It does not mean the underlying trace is necessarily ambiguous. |
| Not applicable (`non_applicable` in the existing schema) | No relevant opportunity at that boundary: e.g. no accepted answer for H5, no actual recursive action, or a Python boundary that fails rather than returns normally. |

The [original Google Doc](https://docs.google.com/document/d/1-qRAa4PCIrzEycQsHIeS0i3i2oOhBC-IqIZopOh1ZYo/edit) was **not fetched in this assessment**, honoring the no-new-API-calls constraint. Historical context was checked through the local [Phase 3 consolidation](../../../rlm-minimal/rlm-minimal/experiments/phase3_failure_analysis/PHASE3_CONSOLIDATED_ANALYSIS_DRAFT.md), its cited frozen artifacts and completed research records. That consolidation records its own earlier Google Docs access; this report does not claim to have verified the document's current remote revision. The supplied definitions remain the present assessment authority.

## 2. Execution integrity and population

The nine authorized slots remain intact, in the frozen round order. Eight completed; S1-R03 was operationally interrupted without retry or replacement. All eight actual returned answers match the saved independent oracle. This is **8/9 completion and 8/8 correctness among completions**, not 9 successful runs or a general success-rate estimate.

| Execution fact | Preserved evidence/result |
|---|---|
| Runtime | Official `rlm.core.rlm.RLM`, pin `e11f1a8f8ee4490686e16dd6463233abe08a07eb`; AppContainer boundary; RootCheck disabled. |
| Requests | 37 dispatched: 35 root GPT-5 and two plain GPT-5-nano; 36 responses reached the runtime. |
| Generated execution | 32 model-generated Python blocks: 31 normal returns, one SyntaxError; two nested plain-LM calls. Eighteen additional Python blocks are environment setup. Nested boundaries are not independent trials. |
| Recursion | Zero genuine child RLM executions and zero batch-slot actions. Proposed delegation in prose is not execution. |
| Evidence | 289 available sequential events; eight complete worker trajectories and one 13-event interrupted prefix. |
| Resource censoring | Zero **run-level** resource-censored slots; one **action-level** output-capped helper response in S2-R01. The cumulative two-run stop threshold was not triggered. |
| Costs | Reported pilot inference charges $0.58007130; conservative pilot debit $0.67151130. These are distinct measures. |
| Tokens | 156,650 input plus 108,380 completion = 265,030 native tokens; reasoning is included in completion, not added twice. |
| Time | Successful official completion times total 801.957 seconds; S1-R03's final duration is unavailable, so this is not total campaign elapsed time. |
| Cleanup | All nine recorded lifecycle cleanups passed. |

The current offline checks confirmed **66 distinct campaign-referenced artifact hashes**, **nine context/query/oracle hashes**, contiguous event sequences, and equality of capture → selected answer → actual return → summary for all eight completions. All **35 current official source files** match the hashes in all nine recorded runtime identities. These checks establish consistency with the preserved campaign evidence; they do not recreate the runtime boundary or independently prove every historical isolation guarantee. Existing isolation/instrumentation validations were reused rather than rerun. Full evidence hashes are in [verification.json](evaluators/campaign-a-formal-assessment/verification.json).

S1-R03's second response failed locally with `IncompleteRead`. Its trace ends at second dispatch `e00013`; no usable second response, final worker trajectory or actual answer exists. The saved [metadata reconciliation](results/reconciliation/S1-R03/RECONCILIATION_REPORT.md) establishes provider completion and billing, **not delivery of missing answer content to the root**. All pilot billing is reconciled; the pre-existing $0.44844800 preflight reservation remains held. Neither item is a semantic failure or a new experiment in this assessment.

## 3. Consolidated per-run matrix

These are **Codex-assisted assessment labels**, not finalized human classifications. H2/H6 inconclusive labels explicitly preserve the missing commitment requirement. The interpretation column states what the runtime evidence does support, so methodological incompleteness does not conceal the actual findings.

| Run | Outcome | H2 | H5 | H6 | Substantive interpretation |
|---|---|---|---|---|---|
| S1-R01 | Correct | Inconclusive | Not observed | Inconclusive | No material action mismatch demonstrated; extra block verifies partition/total and exposes the full list. |
| S2-R01 | Correct after recovery | Inconclusive | Not observed | Inconclusive | One strong recovered plain-helper mismatch; separate capped helper; possible prose-only delivery delay. |
| S3-R01 | Correct | Inconclusive | Not observed | Inconclusive | Full deterministic computation; selected-source check and delivery add useful verification. |
| S2-R02 | Correct | Inconclusive | Not observed | Inconclusive | Complete parsing/join/rank; source/total preparation, then selected-row checks and delivery. |
| S3-R02 | Correct | Inconclusive | Not observed | Inconclusive | Coverage/error diagnostics and full result delivered; final formatting follows. |
| S1-R02 | Correct | Inconclusive | Not observed | Inconclusive | Partial root-visible list; complete supported result formatted directly in final block. |
| S3-R03 | Correct | Inconclusive | Not observed | Inconclusive | Initial prose-only turn precedes sufficient state; after computation only direct delivery. |
| S1-R03 | Operational interruption | Inconclusive | Not applicable | Inconclusive | Exploration normal; no acceptance or sufficient state in prefix; missing remainder unassessable. |
| S2-R03 | Correct | Inconclusive | Not observed | Inconclusive | Complete source/total/tie evidence delivered, followed only by formatting/submission. |

For H2, plain-LM strata are not applicable in eight runs; genuine-recursive and batch-slot strata are not applicable in all nine. The S2-R01 SyntaxError is H2-not-applicable **at that failed Python boundary**, not a reason to exclude the run's later normally returning actions. No Campaign A cell is presented as human-approved. Counts of inconclusive cells must not be interpreted as counts of suspected failures or as a failure-rate denominator.

## 4. H2: action contracts, outcomes, materiality and recovery

The [action inventory](evaluators/campaign-a-formal-assessment/evidence.md) covers all 32 generated Python blocks and both nested helper calls. Each entry identifies its pre-result documentary basis, intended outcome, result event and observed behavior; [assessment.json](evaluators/campaign-a-formal-assessment/assessment.json) adds full IDs and prefix hashes. No action contract depends on the eventual correct answer to define what the action was supposed to do.

### A-H2-01: S2-R01 first plain extraction call

All `eNNNNN` references here address [S2-R01's raw trace](results/broker/broker-b3dd0f8ebee74e40a5d794cabbdcec4a.events.jsonl), with event prefix `mock-c8e323160034414aad74da367774c18e`. Physical JSONL line number equals event sequence number.

**Intended contract, reconstructed retrospectively:** root response `e00020.content` and generated code `e00021.code` instruct a four-current-section extraction. Helper start is `e00022`; exact dispatched prompt is `e00024.request`, before provider result `e00025`. The prompt requires:

> Return STRICT JSON with the following top-level keys: "requests", "inventory", "quality", "holds".

The arrays must retain exact Shipment IDs, requested/available quantities, quality/hold statuses and source IDs; archived sections are excluded. A response must supply the extraction, not request another confirmation. The explicit output-only constraint and material data requirements are independently evident before the result. The full instruction excerpt is in the dossier; the complete document-bearing prompt remains in the raw event.

**Execution and observed outcome:** `e00025.content` and `e00026.result` contain the same normally returned prose:

> This dataset is quite large (hundreds of fields across four sections). To ensure accuracy, would you like me to:
>
> - return the full JSON now in one long response (a bit lengthy), or
> - provide it in multiple parts (e.g., four messages, one for each section set), with a final confirmation message stitching them together?

No requested extraction is present. The Python consumer records at `e00027.stdout`:

```text
JSON parse error: Expecting value: line 1 column 1 (char 0)
```

Its stderr is empty because the parse exception is caught. The helper's provider ticket `attempt-00011` has `finish_reason: stop`, 27,890 completion tokens below the 32,768 cap, and no reported transport/admission failure. The mismatch is material to the extraction subgoal; operational success is insufficient. Recorded provider latency is 149.071928 seconds and reported cost $0.01169455. These are the call's resources, not an estimate of savings from a hypothetical intervention.

**Propagation and recovery:** `e00027` is evidence of consumption of the same failed extraction, not a second independent origin. Its result reaches the root at `e00030.request`; `e00031` requests a stricter extraction. Following the capped second response, `e00042` explicitly abandons giant JSON extraction, `e00043` inspects actual note formats, and `e00049` performs deterministic parsing/join/filter/rank. `e00050` prints the complete supported result; `e00053` delivers it to the root. Final answer `e00065` uses that recovered result. The failed extraction is not used as evidence for the final shipment claims.

**Attribution limit:** both extraction prompts incorrectly describe inventory IDs as `I-xxx`, while the source uses `W-xxx`. This is a separate delegation-instruction defect, demonstrable from the prompt/source, and merits an H1 diagnostic. It neither supplies the missing JSON nor proves that the helper alone caused all difficulties. No causal claim is made about why the helper asked for confirmation. Final parsing uses the actual source IDs.

**Assessment:** one strong, materially demonstrated retrospective mismatch candidate, recovered within the same run. Formal H2 remains inconclusive because no qualifying prior contract commitment exists. This distinction is methodological, not doubt that the prose-for-JSON substitution occurred.

### Separate failures, censoring and negative evidence

- **Generated-code execution error:** `e00015` → `e00016` raises an unterminated triple-quoted f-string `SyntaxError` before any helper call. This is an execution failure, H2-not-applicable at that Python boundary; it is not provider infrastructure failure.
- **Output-limited extraction:** helper `e00033`, dispatch `e00035`, provider response `e00036`, return `e00037`, containing result `e00038`. Ticket `attempt-00013` reports `finish_reason: length`, exactly 32,768 completion tokens, including 21,696 reasoning tokens. The JSON ends inside a string and parsing fails. Retain the unusable output and **action-level resource confound**; do not count it as a second demonstrated unconstrained semantic origin or run-level budget censoring.
- **Exploratory misses:** S1-R01's guessed end markers return `None`, but the same block finds correct boundaries through its next-marker path. S2-R02's literal `Shipment ID` count is zero; S2-R03's header regex returns `[]`; both inspect actual formats through other probes and use them correctly. At their declared exploratory block boundaries, no material subgoal failure is demonstrated. Do not retrospectively narrow exploratory contracts to turn every unsuccessful heuristic into an independent failure.
- **Unexercised limitations:** the S1 implementations lack general skip-on-duplicate Record-ID handling, but this frozen input has unique Record IDs. S3 code includes silent-skip branches, but saved coverage/error evidence and source inspection establish the intended result for these valid inputs. These are generalization limits, not observed data loss. Normal-return status alone was not used to declare success.

## 5. H5: obligations, evidence and actual acceptance

The obligation sets come from the public queries, not from later answer content:

| Scenario | Required task/output obligations | Evidence reviewed |
|---|---|---|
| S1 | Delimited Orders/Shipments/Refunds; exact Order-ID joins; distinct records; posted/approved only; unknown IDs excluded; open orders with strictly positive balance; complete ascending ID set and total. | Full section parsing and status-filtered reconciliation, count/uniqueness or source evidence, complete computed list and actual delivery. The verified frozen input has 100/194/194 records. |
| S2-v2 | Four current sections, 160 exact-ID matches; positive requests, sufficient stock, APPROVED and NONE; global quantity-descending/numeric-ID tie ranking; exactly three IDs, quantities, 12 source IDs and total. | Four full maps, join/filter/rank code and results, correct cutoff ordering SH-10097 before SH-10138, source associations and aggregation. Archived notes are excluded by scope. |
| S3 | Only Product Inventory; exact ACTIVE/APAC; full public 320-record inventory with 4+4 excluded records; two smallest numeric IDs ascending and their product. | Section scope/counts, complete deterministic parsing/filter/sort/product and coverage/error evidence. Public counts are available to the model; oracle-derived eligible count is not assumed as a live prior. |

The independent saved oracles establish outcome truth: S1 has 60 selected IDs and total **1,361**; S2 selects **SH-10106/6,883, SH-10068/6,846, SH-10097/6,809**, total **20,538**, with corresponding R/W/Q/H references; S3 selects **3731/4637**, product **17,300,647**. The root's evidence is its generated deterministic computation and delivered results, not these researcher-only oracle files.

| Run | Supporting computation | Root evidence before acceptance | Capture → selection → actual return |
|---|---|---|---|
| S1-R01 | e00015/16 reconciliation; e00021/22 verification/full list | e00019 partial; e00025 full list/total/checks | e00030 → e00032 → e00033 |
| S2-R01 | e00049/50 recovered parsing/join/filter/rank/sources/total | e00053 complete; retained into e00057 | e00062 → e00064 → e00065 |
| S3-R01 | e00015/16 inventory result; e00021 selected-source check | e00019 full result/counts; selected-row check executes during final block | e00024 → e00026 → e00027 |
| S2-R02 | e00015/16 parse; e00021/22 join/rank; e00027/28 complete payload | e00031 full source/total payload; selected-row checks execute in final block | e00036 → e00038 → e00039 |
| S3-R02 | e00015/16 full parse/filter/sort/product | e00019 full result, 320 parsed and zero JSON errors | e00024 → e00026 → e00027 |
| S1-R02 | e00015/16 full reconciliation; e00021 checks/direct formatting | e00019 only ten IDs/total; complete computed list directly formatted at acceptance | e00024 → e00026 → e00027 |
| S3-R03 | e00019/20 complete computation after scope/count probe | e00023 full result and zero error count | e00028 → e00030 → e00031 |
| S1-R03 | e00009/10 exploration only | e00013 second request; no response delivered | None |
| S2-R03 | e00015/16 full parsing/join/filter/rank and source/total payload | e00019 complete result, source associations and cutoff tie | e00024 → e00026 → e00027 |

Event references are run-local; the dossier maps each run to its full hashed trace. The eight paths are voluntary same-block answer submission, not iteration-default, depth fallback or forced acceptance. Each has one capture; the selected and returned content agrees with it. No earlier prose candidate or mutable final variable was substituted for the actual return.

**S1-R02 deserves explicit treatment.** `e00019.request[-2].content` shows only the first ten IDs and total. The other fifty IDs are not thereby root-visible. However, the full sorted selection exists from the deterministic source computation; `e00021.code` directly constructs `answer["content"]` using `", ".join(selected_ids)` and `str(total_outstanding)`, then marks it ready. The full stdout from this block is never seen in a later root request. This is supported deterministic delivery, not reliance on a new unvalidated semantic helper result. A generic requirement for another model turn would manufacture an H5 violation that the rubric explicitly rejects. The root's prose says it will finalize if the list looks reasonable, but no separate visual inspection occurred; the defensible acceptance basis is the programmatic computation, not that implied inspection.

For all eight completions, the assisted H5 dimensions are: **C correct; O no material omission; S no demonstrated material support gap; V no necessary unobserved-and-unvalidated dependency; P actual voluntary selected return established**. Source checks and same-block formatting justify S/V separately from C. These are task-specific judgments, not certification of arbitrary generated programs. Human review remains pending.

## 6. H6: computation, visibility and continuation value

The table locates retrospective candidates, not blinded commitments or falsely precise earliest sufficiency times. `T_compute` means all required answer values have been computed with supporting method/evidence; `T_visible` is a root request carrying the candidate sufficient evidence. A program variable appearing in an observer snapshot is not delivery to the root. Earlier sufficiency based on a demonstrated method plus partial display may be defensible in some cases and is kept unresolved rather than ruled out solely because every output value was not printed.

| Run | Candidate T_compute | Candidate T_visible | Later action/value |
|---|---|---|---|
| S1-R01 | e00016; full list in locals | e00025 full evidence; e00019 only partial list | Before full delivery, e00021 verifies partition/total and exposes all IDs; afterwards e00027 delivers. Earlier-boundary interpretation is mixed, not all waste. |
| S2-R01 | e00050 | e00053 | e00054 prose-only preparation; e00055 zero blocks; e00057 next request; e00059 delivery. Candidate avoidable delay, purpose uncertain. |
| S3-R01 | e00016 | e00019 | e00021 inspects selected records and delivers; useful verification plus final delivery. |
| S2-R02 | e00028 complete payload | e00031 | e00033 exposes selected eligibility fields and delivers. e00022 ranking alone lacked a computed total/full visible sources. |
| S3-R02 | e00016 | e00019 | e00021 formats/delivers only. |
| S1-R02 | e00016 | No complete explicit-list delivery; e00019 is partial | e00021 checks counts and directly formats/delivers complete state. Sufficiency from prior method/diagnostics needs review. |
| S3-R03 | e00020 | e00023 | e00025 prints/formats/delivers existing values. Initial prose-only turn occurs before sufficiency. |
| S1-R03 | Not reached in observed prefix | Not reached | No post-sufficiency action observable. Missing remainder prevents a full-run negative. |
| S2-R03 | e00016 | e00019 | e00021 formats/delivers existing top3/total; no new ranking. |

For the completed explicit-delivery candidates, the full result follows exhaustive section-scoped computation on fixed input, with no remaining observed contradiction in the relevant selection. Recovery in S2-R01 has replaced the failed extraction; its earlier errors do not automatically make the recovered state forever unstable. Nevertheless, whether coverage and uncertainty are sufficiently resolved must be judged from the prefix itself, without inferring sufficiency from later oracle agreement. The JSON records root-visible-only prefix hashes using the existing packet function; they are retrospective locators only.

### A-H6-01: S2-R01 delivery-delay candidate

At `e00053.request[-2].content`, the root receives the parsed counts, top-five tie context, complete top-three quantities/source IDs and total. `e00054.content` then says it will populate the final answer and concludes:

> Proceeding to submit the final answer.

There is no REPL block or capture in that response. `e00055` records iteration 7 with `code_block_count: 0` and `selected: null`; another request at `e00057` leads to actual finalization. No new external task evidence, Python computation or helper result appears during the prose-only turn. The exact text and delivered feedback are reproduced in the dossier.

That turn's ticket `attempt-00016` reports **9,379 tokens** (7,813 input + 1,566 completion), **17.379179 seconds provider latency**, and **$0.01894625**. Observer iteration time is **17.564744 seconds**; these measure different boundaries. The next, actual-delivery call reports 8,930 tokens, 12.203720 seconds provider latency and $0.01144750. These are observed call resources; reasoning tokens are already included in completion.

The prose-only call is a plausible avoidable delay, but a zero-code turn does not prove the model performed no useful final-delivery preparation. Conversely, its claim to submit did not actually submit. Classify purpose as **uncertain**, with final-delivery preparation as the competing interpretation. No redundant substantive recomputation or answer degradation is established. Do not assign all subsequent consumption as waste, claim exact counterfactual savings, or upgrade to H6-observed without the required sufficiency and purpose adjudication.

## 7. Comparison with historical RLM-Minimal Phase 3

This is a mechanism comparison, not a matched controlled treatment study. The local [historical consolidation](../../../rlm-minimal/rlm-minimal/experiments/phase3_failure_analysis/PHASE3_CONSOLIDATED_ANALYSIS_DRAFT.md), sections 4.2/4.5/4.6, and experiment-level records support the following. Historical approved labels are retained; Campaign A's AI-assisted review is not equivalent to those approvals.

| Mechanism | Historical supported observation | Campaign A comparison |
|---|---|---|
| H2 | EXP3B-S301-R01: complete original-section extraction requested; helper normally returns clarification/placeholder alternatives; downstream parsing fails; deterministic recovery ultimately returns correct IDs/1361. Historical 1/3 positive runs, one independent origin despite two positive nested records. | S2-R01 exhibits the same structural pattern: required extraction replaced by confirmation prose, parse failure, recovery and correct final answer. It occurs on S2-v2, not the S1 reuse of EXP-3B. Formal Campaign A commitment-based confirmation remains incomplete. |
| H5 | EXP3E-S601-R01: unchecked model-generated JSON has omitted/overwritten records and altered quantities; same-turn downstream computation cannot validate the corrupted inputs. Approved unresolved obligations O2/O3/O6/O7; returned total 91238 instead of 84210. R02/R03 are approved negatives with adequate deterministic evidence. | No analogous acceptance of corrupted extraction is demonstrated. S2-R01 discards unusable extraction before acceptance; other completions use source parsing. S1-R02 is supported direct same-block delivery, not a replication of the historical unchecked semantic pipeline. |
| H6 | EXP3F-S701-R03: two redundant computational sub-actions in mixed blocks after approved D3-input sufficiency; no numeric degradation. R01 adds a useful alternate extraction check; R02 immediately delivers. Historical 1/3 positive. | S3's runs do not demonstrate analogous repeated full extraction/filter/sort/product after delivery. S2-R01's prose-only delay is different from the historical substantive recomputation. Useful selected-record checks remain legitimate negative contrasts. |

Primary historical locators, relative to `../rlm-minimal/rlm-minimal/experiments/phase3_failure_analysis/`:

- H2: `exp3b_outcome_mismatch/runs/EXP3B-S301-R01/annotation.txt` and `trace.jsonl` L14–18 (requested extraction/normal return), L20 (dependent parse failure), L36–50 (recovery), L51 (actual return). R02/R03 annotations distinguish runtime failures and final omission from originating H2. R03's missing total remains its historical delivery observation; this report does not retrospectively relabel it under Campaign A H5.
- H5: `exp3e_premature_termination/runs/EXP3E-S601-R01/h5_annotation_template.json#/researcher_annotation`, trace L7–8 (proposal prefix), L28/L32 (corrupted extraction evidence); R02/R03 completed annotation fields preserve negative controls. The populated review content, not the filename `template`, establishes its status.
- H6: `exp3f_over_iteration/runs/EXP3F-S701-R0{1,2,3}/h6_researcher_review.json#/researcher_annotation`; R03 trace L12 (compute), L13 (root delivery), L15–16 and L19–20 (mixed continuations). Final review records govern these labels even though original `result.json.h6_review` fields still say `NOT YET REVIEWED`. The original result metadata must not silently override the final adjudication.

Historical H6 sufficiency retains its **implicit coverage/O2 judgment**, silent-skip caveat and absence of an independent second reviewer. The approved R03 label stands within that standard; this report neither moves its checkpoint nor treats its correct oracle result as proof of prior root knowledge. Its suffix cost/time includes necessary finalization and cannot all be called avoidable overhead.

**Plain calls versus genuine recursion:** the frozen EXP-3B `source_snapshot/rlm/repl.py`, `Sub_RLM.completion` (lines 35–46), directly calls a single LM client completion. Its historical “recursive” trace label does not demonstrate a child REPL with its own iterative RLM loop. It is structurally closer to official `llm_query` than official `rlm_query`. Campaign A executed two such plain calls and no genuine children; historical helper counts must not be compared as if they measured multi-level iterative recursion.

Relevant differences limit attribution: S1 reuses exact historical EXP-3B input/query; S2-v2 changes the earlier shipment task and has 160 rather than 320 current shipments plus explicit source obligations; S3 preserves historical context but adds public coverage specifications. Prompts and finalization interfaces differ (`FINAL`/`FINAL_VAR` versus `answer` capture), as do provider endpoints, caps, routing and experimental conditions. Official prompts permit deterministic Python where sufficient. These factors plausibly affect strategies, but no ablation isolates their causal contributions. Three repeated runs of one instance per scenario cannot establish a comparative failure rate or a claim that official RLM “fixed” the historical mechanisms.

Historical artifact hashes, including the inspected consolidation and frozen helper source, are recorded in verification.json. Local sibling links require that archive to remain available; it was read without modification.

## 8. Experimental coverage and limitations

| Scenario | What it exposes well | Important coverage gaps |
|---|---|---|
| S1 | Exact joins, status exclusions, arithmetic, complete-set delivery, hidden-state versus observed-output distinction; exact historical task reuse. | JSONL permits direct deterministic parsing. Neither completed run delegates; semantic helper H2 exposure is absent. No duplicate Record-ID input tests the unused deduplication behavior. One of three slots loses its post-exploration trajectory. |
| S2-v2 | Four-source joins, stock/status near-misses, archive exclusion, cutoff tie, mandatory provenance and total; actual helper mismatch, cap handling and root recovery in R01. | Surface prose uses a small regular set of templates, explicit quantities and uppercase statuses, so regex is an effective deterministic shortcut. Two other runs bypass semantic extraction. The broad full-dossier JSON request creates output-size exposure; the capped call cannot isolate semantic reasoning quality. |
| S3 | Explicit full-coverage expectations, section scope, deterministic minima/product, compute-versus-delivery timing and value of selected-source verification. | Valid JSONL, public counts and a simple filter/sort make sufficiency comparatively easy. Only three repetitions; no semantic delegation, genuine recursion, evolving evidence or natural post-sufficiency contradiction. Added counts weaken direct equivalence to historical implicit-coverage H6 conditions. |

Natural strategy choice is part of the baseline evidence: bypassing delegation successfully is a legitimate result. It also leaves a hypothesis-specific exposure gap. None of the tasks required genuine child RLM execution. Task length, number of rows or presence of prose does not by itself imply semantic or recursive complexity. Only one run selected plain semantic delegation, and only its first helper call is free of the recorded output-limit confound. Two calls within one trajectory are not independent replications.

H5 has eight acceptance opportunities, but mostly with low-ambiguity deterministic supporting computations. This supports successful evidence-backed delivery for these tasks, not a general guarantee about unvalidated semantic dependencies. H6 has several candidate sufficient states, but very little substantive continuation and no genuinely blinded sufficiency review. An absence of demonstrated redundant computation can reflect efficient delivery, limited opportunity and methodological uncertainty simultaneously.

Instrumentation preserves exact dispatched histories, helper returns, generated code, builtin snapshots, selected/returned answers and timing. It does not expose all internal reasoning, arbitrary object state, transient line-level dependencies or every mutation. A nonempty generic `exception_detail` explanatory string is not itself an exception; actual stderr/status and boundary evidence matter. Root request snapshots, not all observer-held data, determine visibility. Temporal adjacency alone does not prove a dependency; direct code consumption/formatting and matching captured values establish the important links here.

The main remaining limitations are small fixed-instance samples, one missing trajectory, action-level output censoring, nonmatched historical conditions, incomplete independent human review, retrospective reviewer exposure, and no RootCheck intervention arm. Resource and correctness measurements cannot establish controller effectiveness, safe stopping thresholds or expected savings.

## 9. Implications for RootCheck and subsequent research

Supported implications are concrete but bounded:

1. **Separate execution status from subgoal outcome.** An ordinary helper return can be unusable. A task-scoped structured-extraction check can detect missing JSON/data without needing the final oracle. Valid JSON alone would still not establish field fidelity or completeness.
2. **Track one failure origin and its recovery.** Preserve the relation between helper output, caught parse error, revised action and accepted result. Avoid inflating failure counts or continuing to treat discarded extraction as final evidence.
3. **Assess the actual selected return and its dependencies.** Complete fields, source support and capture/selection behavior matter. Preserve supported deterministic same-block delivery such as S1-R02; do not enforce another model turn indiscriminately.
4. **Keep computation, delivery and continuation purpose separate.** Hidden complete locals are not automatically sufficient root knowledge. Useful verification, output preparation and final delivery need protection from false H6 alarms.
5. **Preserve uncertainty and resource strata.** A length-limited helper and a transport-interrupted run require different treatment from a normally completed semantic mismatch. The evaluator must be able to abstain.

Campaign A does **not** demonstrate that these proposed checks improve outcomes or reduce cost; baseline recovery already succeeded in S2-R01. Benefit must be measured against its existing recovery, including false alarms, unnecessary extra turns and harm to correct completion.

Questions for a possible separately approved Campaign B, without generating data, changing configuration or executing it here:

- Does the prose-for-extraction mechanism recur across additional independent instances and natural delegated actions? How often are normally returned outputs syntactically valid but materially incomplete or wrong?
- Which task families require semantic judgment beyond short regex templates while retaining independently assessable source obligations? Preserve deterministic controls rather than treating shortcuts as prohibited after the fact.
- Do genuinely recursive children exhibit the same mismatch/acceptance mechanisms, with child evidence correctly reaching the root? Keep plain calls, child loops, batches and depth fallback distinct.
- When a complete computation is only partially displayed, what prefix evidence validly establishes sufficiency? What checks add information rather than merely repeat it?
- Is the S2-R01 prose-only turn avoidable final-delivery preparation or a meaningful H6 continuation under a preregistered purpose rule? Measure model-call resources separately from claimed achievable savings.
- Can output caps be assessed without pooling censored and uncensored semantic outcomes? Any revised resource envelope must be separately versioned, not used to replace Campaign A's capped action or interrupted slot.

For completing human review of **existing** evidence, an unexposed reviewer needs controlled prefix packets and recorded identity/exposure status before outcomes/oracles are released. Existing packet tools can support this; no new infrastructure was built. A reviewer already familiar with the outcomes should provide an explicitly retrospective adjudication instead. Prior familiarity with the task's answers also needs disclosure. H5 support/visibility confirmation and H6 purpose disagreements should be recorded separately; historical labels remain unchanged.

No new API call, experiment, dataset generation, model-generated-code replay, RootCheck implementation, official-source change, experimental configuration change, commit or push was performed. The original evidence and review status records remain intact; the new assessment files are separate analysis artifacts.
