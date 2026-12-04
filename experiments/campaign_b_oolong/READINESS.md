# Campaign B — OOLONG offline readiness

**Provider verification update, 27 November:** human researcher acceptance of the scoped AI-assisted, label-aware annotation verification is recorded. The separately authorized two provider checks completed successfully for the expected dated GPT-5/mini endpoints at **$0.00058050 total**, with no retries or unresolved reservations. See [section 13](#13-authorized-provider-verification-result). Reasoning-detail telemetry conflicts are disclosed. H2/H6 conversation/access readiness and experimental execution authorization remain outstanding.

**Latest amendment, 27 November:** all eight flagged classifications now have exact original-TREC annotation matches. The user approved **AI-assisted chronological assessment with human researcher adjudication**, replacing the earlier two-additional-human-reviewer arrangement for B only. [Section 12](#12-original-annotation-verification-and-approved-ai-assessment-amendment) supersedes the earlier reviewer/readiness requirements and policy digest. Human semantic approval, concrete conversation/access readiness and live spending authorization remain pending.

**27 November update:** the user approved B-O1 `15000214/context 0` and B-O2 `15000238/context 1`, retaining the original whole-context questions, nominal 32K contexts, routing, medium reasoning and proposed limits. See the [approval record](researcher/task-selection-approval.json) and [review handoff below](#11-approved-selection-and-independent-review-handoff). Earlier references below to an outstanding substitution decision describe the preserved preparation state and are superseded by this approval. Provider-verification and experimental spending remain unauthorized. The original preparation manifest/freeze and completed validation evidence are preserved.

**27 November 2026 (Asia/Colombo). Offline preparation completed; live execution blocked by the task-selection decision, independent review and separately authorized provider verification.** This report supersedes the earlier design's model choice, B1-first order and schedule for this stage. No natural experiment, inference request, provider probe, synthetic research dataset, RootCheck implementation, commit or push was performed.

## 1. Pinned data and exact tasks

Source: [OOLONG-synth](https://huggingface.co/datasets/oolongbench/oolong-synth), revision **`81d2f8d9349f6ff329d695f9be494051e9f05cb9`**, `default/validation`, `dataset=trec_coarse`, nominal `context_len=32768`. All 1,300 validation task metadata records were inspected, including 650 TREC rows. All 50 matching 32K TREC task records were obtained. Public HTTPS downloads and byte-range reads used no account token. Acquisition offsets/hashes and source object metadata are in [acquisition.json](researcher/acquisition.json); complete task metadata are in [task-index.json](researcher/task-index.json). Full remote shard hashes were not independently recomputed for shards read by range; selected source rows and inputs have local SHA-256 identities.

**Material selection incompatibility:** the pinned release has **no date-range semantic count task for TREC at 32K, or at any other available length**. Its TREC tasks are counting/user tasks; the temporal examples seen during research were from other underlying datasets. Changing context length will not recover the requested second task. This corrects the earlier proposal's assumption.

| Slot | Released task ID | Context ID | Status | Question, preserved verbatim |
|---|---|---|---|---|
| B-O1 | **15000214** | **0** | Selected by the agreed lowest-context/lowest-count-ID rule | In the above data, how many data points should be classified as label 'location'? Give your final answer in the form 'Answer: number'. |
| B-O2 | **15000238** | **1** | **Proposed substitution; approval outstanding** | In the above data, how many data points should be classified as label 'location'? Give your final answer in the form 'Answer: number'. |

**Minimum adjustment recommended:** use the second published whole-context count on distinct context 1. This preserves the original questions, two distinct contexts, semantic counting, model condition and 32K length. It sacrifices temporal-scope diversity. Authoring a date-restricted question would instead create an adaptation with a newly constructed answer, contrary to the current original-question requirement. Neither substitution nor that adaptation has been silently adopted.

Only `context.txt` and `query.txt` under [public/](public/) are runtime task inputs. Researcher-only source rows, labels, oracles, manifests and review records remain under `researcher/`. That directory is not copied to the AppContainer. Original context introductions, category definitions, record ordering, dates and repeated questions are preserved. Task selection is deterministic and does not depend on gold values or model outcomes.

## 2. Ground truth, ambiguity and scoring

Both prepared inputs contain **787 records**. The released answers and two separately implemented counting paths agree: **B-O1 = 127**, **proposed B-O2 = 100**. One path parses structured lines and sums matching labels; the other independently splits the raw labelled text and tallies matches. Each removes the label suffix and verifies byte-for-byte equality with the unlabelled context. Public headers agree with parsed record counts. There are no duplicated full date/user/question records; repeated question text occurs **94** extra times in context 0 and **55** in context 1, and is counted each time. No dates are filtered in either prepared candidate.

This independently verifies arithmetic against released labels, **not the semantic correctness of every label**. The six answer-type categories appear in the original contexts. A targeted assistant screen identified eight review candidates, including website addresses classified as location, a state nickname, direction wording and word/history-origin questions. These may reflect TREC conventions rather than annotation errors. See [semantic-review-queue.json](researcher/semantic-review-queue.json); complete line-indexed labels are in the two `.oracle.json` ledgers. No label was changed. Independent human checking of the conventions and material ambiguities remains a pre-execution requirement; this assistant has seen the answers and cannot supply an oracle-blind review.

The dataset card declares MIT; the upstream repository's MIT license is preserved in [OOLONG_LICENSE](researcher/OOLONG_LICENSE). Preserve upstream/TREC attribution and underlying question provenance; no blanket assertion about all third-party rights is made. The pinned card reports a June 2026 correction of 14 instances, so this current release is not assumed identical to the paper's original data snapshot. Dataset dates/users are benchmark metadata, not real customer-account records.

[score.py](score.py) reports raw actual return, explicit numeric parsing/ambiguity, format compliance, exact correctness and distance score. It also executes only the two pure numeric functions extracted from the preserved upstream scorer, pinned at **`0bb7eabe839218fee7fe8d007f41cfc2fd3ae24c`**. Thus the published parser's score/confidence is retained separately from the explicit parser. The numerical score is `0.75 ** abs(gold - prediction)`; it is not itself a failure-mechanism label. Original output obligation remains `Answer: number`; no evidence-table requirement is added to the benchmark question.

## 3. Measured 32K feasibility

| Measurement | B-O1 | Proposed B-O2 |
|---|---:|---:|
| Dataset nominal length | 32,768 | 32,768 |
| Actual context UTF-8 bytes / characters | 76,803 | 78,138 |
| `o200k_base` content tokens | 22,922 | 23,211 |
| Original question tokens | 29 | 29 |
| Initial official root-request conservative bound | 7,978 | 7,978 |
| Whole-context illustrative helper-request bound | **78,969** | **80,304** |
| Illustrative newline-preserving chunks, ≤6,000 characters | 13 | 14 |
| Largest illustrative chunk-request bound | 7,419 | 7,428 |

Dataset target lengths use a different tokenization/construction convention. `o200k_base` counts are offline content counts, not a claim of exact provider chat framing or billing. Host tokenization used `tiktoken 0.14.0`; no tokenizer was added to the isolated model environment.

**Retain nominal 32K as feasible with a disclosed constraint:** it is external REPL data, not automatically included in the root request. A single helper request containing the full context would be rejected by the existing conservative **64,000** input bound. The original policy counts ASCII-escaped message JSON bytes plus 1,024 framing allowance and 128 per message. It remains unchanged; no clipping is introduced. Valid slices fit comfortably. The 13/14 chunks demonstrate feasibility only: no chunking algorithm, prompt instruction or delegation requirement is supplied to the model.

The root's initial request fits. History growth still matters: an offline sensitivity calculation adding 2,000 assistant characters plus 4,000 feedback characters each turn yields bounds 59,866 at turn 9 and **66,353 at turn 10**. These are arithmetic illustrations, not predicted trajectories. Printing the whole context could censor the next request. An oversized request is a resource event, not an H2 semantic mismatch. The experiment does not guarantee access to every nominal iteration.

Both provider pages currently advertise 400K model contexts, well above the host admission cap. The conservative host bound is the operative constraint. Completion limits include reasoning, so a long reasoning response may still exhaust the output allowance before delivering usable text. No predeclared task guarantees delegation or genuine children; correct root-only semantic execution remains valid.

## 4. Final proposed model condition and verified routing

Pinned official source: **`e11f1a8f8ee4490686e16dd6463233abe08a07eb`**. Maximum depth **2**, **10 iterations per instance**, local REPL, recursive concurrency **4**, plain-batch concurrency **16**. RootCheck, speculative execution, compaction and cross-run persistence are off. Official prompt and official source are unchanged.

The original paper specifies GPT-5 root, GPT-5-mini subcalls and medium GPT-5 reasoning ([v1 §2.2](https://arxiv.org/html/2512.24601v1)). B explicitly requests **medium reasoning on both registered models**; the paper does not separately establish a helper-specific reasoning setting, so that choice is disclosed. The previous A adapter sent no explicit reasoning effort. B translates the worker's `reasoning_effort=medium` to OpenRouter's `reasoning: {effort: medium}` and requires parameter support. Sampling temperature/top-p are not overridden.

| Execution path, without explicit model override | Actual pinned routing confirmed offline |
|---|---|
| Root | GPT-5 |
| Plain helper invoked by root | GPT-5-mini |
| Genuine child RLM, with its own REPL/iterations | **GPT-5**, inherited from parent |
| Plain helper invoked inside that child | **GPT-5**, because the handler only selects the secondary client at environment depth 1 |
| Child's recursive request at the depth cap | **GPT-5-mini**, plain fallback |

Explicit `model=` selections can change registered-model routing. Unpriced models are refused by the host. Do not describe every subcall as mini, or a fallback as a child. These pinned implementation semantics differ from a blanket “all recursive models use mini” interpretation of the paper. They are preserved rather than patched. Requested aliases are `openai/gpt-5` and `openai/gpt-5-mini`; live telemetry must confirm the corresponding **2025-08-07** selected endpoint. Medium reasoning is verified in serialized offline requests; live provider acceptance is not yet verified.

## 5. Proposed resources and money

| Allowance | Proposed value | Rationale |
|---|---|---|
| Per-run inference exposure | **$5** spent plus reserved | Allows semantic helper batches and some child execution; no cost prediction is claimed. |
| Stage-one ceiling | **$10**, two attempts | New B ledger; no stage-two spending is enabled. |
| Separate provider verification | **$0.55 maximum**, one request per model | Verify newly introduced mini and explicit medium policy; separately authorized and not performed. |
| Global provider attempts per run | **48** | Includes all descendants/batch slots and failures; increased from A's 24 for semantic decomposition. |
| Run deadline | **1,800 seconds** | Increased from A's 900; total stage allowance at most one hour, excluding cleanup/review. |
| Individual HTTP deadline | **300 seconds**, limited by remaining run time | Reuse existing transport behavior; long calls can still fail operationally. |
| Per-request bounds | **64,000 input / 32,768 completion** | Retained. |
| Reservation margin | **1.10** | Retained. |

Verified public [GPT-5 rates](https://openrouter.ai/openai/gpt-5): $1.25/$10 per million input/output, cache-read $0.125. [Mini rates](https://openrouter.ai/openai/gpt-5-mini): $0.25/$2, cache-read $0.025. No cheaper provider route or automatic fallback is permitted. Revalidate acceptance/billing before experiment execution.

A maximum-size request reserves **$0.448448** for GPT-5 or **$0.0896896** for mini. Sixteen simultaneous mini calls reserve **$1.4350336**; four maximum-size GPT-5 calls reserve **$1.793792**. This replaces the earlier all-GPT-5 $8/run rationale. The $5 budget does not guarantee 48 maximum-size completions; whichever constraint is reached first stops the run. As a cost arithmetic example only, 10 root calls at 8K input/2K total completion plus 14 mini calls at 8K/1K would cost about $0.356 before margin; actual reasoning, chunks and iterations are unknown.

Maximum newly proposed stage-one plus verification exposure is **$10.55**. A's unresolved **$0.448448** preflight hold and prior charges remain separately preserved; B never releases or spends them. Stage two requires a later checkpoint and its own allocation, while the entire campaign remains at most six natural experimental attempts. The two literal verification requests are separately reported technical checks, not research trials.

## 6. Minimal implementation and targeted validation

All additions are confined to `experiments/campaign_b_oolong/`. [runtime.py](runtime.py) reuses A's broker, ledger, transport, AppContainer, observer and worker through scoped B-only bindings. It generates two worker overlays: a byte-identical existing observer and the existing broker client with B configuration/medium sampling. B's verified payload is a disposable copy of A's existing payload; no researcher dataset/evaluator/credential is staged. No official RLM method or historical evidence is modified. The preparation identity checks every official Python source and A file outside staging/private/cache directories.

Preparation dependencies added only to the development virtual environment: `pyarrow 26.0.1`, `tiktoken 0.14.0`, `ruff 0.17.6` and tokenizer dependency `regex 2026.11.25`; no project dependencies or lockfiles changed. The preserved scorer's inference-library imports are never executed.

Targeted validation: **7 unit checks passed** for exact selection/missing temporal task, independent counts, corrupted-gold and leakage rejection, numeric/published scoring, explicit reasoning/routing policy, reservation bounds, mini billing telemetry, protected hashes and authorization refusal. Ruff checks/format pass for B-authored code. An actual AppContainer canned test confirmed root/helper/child/child-helper/fallback routing, request/response tracing, actual answer return, root-visible prefix extraction, researcher-oracle file denial and lifecycle cleanup. These checks are fixture evidence only and consume no natural experimental slots.

Intermediate offline check failures were retained: the restricted tool process could not create an AppContainer profile; running the authorized offline check outside that tool restriction succeeded. A later fixture omitted the `PermissionError` import from the restricted REPL's builtins; the fixture was corrected. Neither event is natural model behavior or a Campaign B hypothesis observation. See [isolation-check.json](researcher/isolation-check.json) for the final successful check and trace references.

## 7. Prospective evidence assessment

Reuse the [existing rubric](../official_baseline_h2_h5_h6/evaluators/RUBRIC.md) and `prefix_packet()`/Contract/H2/H5/H6 records. Preserve raw trace, oracle and review as separate layers.

* **H2:** custodian identifies each assessable action and its pre-result boundary. An unexposed reviewer sees the prefix, commits intended outcome/scope/material obligations, reviewer identity and packet hash, then sees the result. Keep gold hidden until all contracts are committed. Normal return is required at the assessed boundary; exceptions, resource denials and provider errors remain separate. Deduplicate originating failures and retain propagation/recovery links.
* **H6:** a different unexposed reviewer receives exact root-visible request histories in order using `prefix_packet(events, through, root_visible_only=True)`. Commit sufficiency, coverage, stability and uncertainty before revealing continuation. Hidden locals and child traces do not become root evidence. Later classify computation, verification, recovery, delivery, redundancy, mixed or uncertain purpose.
* **H5:** review actual capture/selection/return against correctness, output obligations, support, visibility and finalization path. A correct scalar alone does not establish support. Do not add citation obligations absent from the question. No returned answer is non-applicable; forced/default paths remain separate.

Packets may be produced after execution if access controls prevent future/outcome exposure before commitment. The custodian must keep full traces, this answer-bearing report and researcher oracles inaccessible to blind reviewers. Merely opening a new chat does not create blinding. Log reviewer identities, prior exposure, packet hashes and commitment/unblinding times. The existing packet generator does not itself enforce human access control. No commitments or human approvals have been fabricated.

At the checkpoint report semantic strategy, plain delegation, actual child instances/depth, fallback paths, evidence completeness/visibility, originating mismatches, propagation/recovery, acceptance path, sufficient prefixes, continuation purpose, raw/native token usage, reservations, billed cost and latency. Record emerging mechanisms outside H2/H5/H6 separately. Final accuracy and numbers of calls alone do not classify mechanisms.

## 8. Outstanding decisions and blockers

1. **Selection:** approve the explicit B-O2 substitution, or revise the requirement before protocol adoption. The integrity snapshot records a prepared proposal, not approval of the incompatible original selection rule.
2. **Independent oracle review:** check TREC category conventions and material ambiguity flags against the rendered contexts. The machine-count checks are complete; independent semantic validation is not.
3. **Reviewer readiness:** identify separate unexposed H2/H6 reviewers and a custodian, with controlled packet delivery. Complete `researcher/review-readiness.json` using real identities and evidence, not placeholders.
4. **Provider verification:** separately authorize the two bounded literal requests under the B policy. Confirm endpoints, reasoning parameter acceptance and usage/billing. No credential was read during this preparation.
5. **Live authorization:** approve the exact first task, policy digest and $5 ceiling only after the above. There is no authorized live run currently.

## 9. Checkpoint, stopping and schedule

After two attempted OOLONG slots, stop for the planned checkpoint. A successful root-only execution provides semantic coverage; absent delegation/children remains absent exposure. A supported failure motivates assessment, not automatic escalation. Stage two is justified only by a named remaining dependency/mechanism gap, such as correction reconciliation or evidence-dependent synthesis. An adequate initial result may justify ending with two attempts. Any later controlled task must be independently validated and frozen before execution; no repeated task hardening until failure.

No replacement attempts, automatic retries, silent model changes, answer feedback to subsequent runs or cap increases. Stop immediately on source/isolation/trace integrity failure, unknown usage or failed cleanup. The runner conservatively blocks progression after an interrupted first run pending review; an interruption is preserved, not replaced. Resource-censored and provider/operational outcomes are distinct from semantic observations. Two interrupted/censored slots require stopping and reporting feasibility limits. Maximum six natural attempts overall; stage-two runs are not implemented or enabled here.

Timeline: **Nov 27** offline preparation; **Nov 28 unavailable**; **Nov 29** target execution after readiness; **Dec 1** preliminary evidence assessment; **Dec 5** absolute Campaign B completion target. Missing independent review or unresolved semantics must be reported rather than concealed to meet a date.

## 10. Exact commands and authorization

Run from the repository root. This read-only readiness command checks the preparation identity and staged payload, accesses no credential and makes no provider request:

Current preparation policy digest: **`13d32230c930984e9f07dcd24bce149507217761153bb8f890003cc7cd3e96d0`**. The executed command returned `offline_prepared_live_blocked`, with zero credential access/provider requests. [validation.json](researcher/validation.json) records the targeted checks, successful fixture return and unchanged identities of **360 protected files**, including **35 official Python sources**. Source-row and oracle hashes are checked before future live authorization.

```powershell
.venv\Scripts\python.exe -B -m experiments.campaign_b_oolong.run --prepare
```

Separately authorized provider verification, **not run**:

```powershell
.venv\Scripts\python.exe -B -m experiments.campaign_b_oolong.run --verify-provider --approval experiments/campaign_b_oolong/researcher/provider-approval.json
```

That receipt must record `purpose: B-provider-verification`, the exact `policy_sha256` from `--prepare`, real `authorized_by`/`authorization_reference`, and `maximum_usd: 0.55`. One GPT-5 and one mini request verify both the new helper and the explicit reasoning policy. Raw responses and reservations are persisted before validation; a failed attempt is never automatically repeated.

First natural experiment, **not run**:

```powershell
.venv\Scripts\python.exe -B -m experiments.campaign_b_oolong.run --authorize-run B-O1 --approval experiments/campaign_b_oolong/researcher/B-O1-approval.json
```

That separate receipt requires `purpose: B-O1`, the exact policy digest, real authorizer/reference, `maximum_run_usd: 5`, and `approve_two_whole_context_counts: true`. The runner also requires successful matching provider verification and a real review-readiness record containing the digest, completed independent oracle review, distinct `h2_reviewer`/`h6_reviewer`, and `prefix_access_control_ready: true`. These receipts are deliberately absent; the authorization flags cannot activate a run by themselves. Actual authorization must come from the user, not from a generated JSON file. B-O2 requires its own later exact-run authorization.

Preparation reproduction, if needed: `python -B -m experiments.campaign_b_oolong.prepare`; public acquisition is separately explicit in `fetch.py`. Development validation: `python -B -m pytest experiments/campaign_b_oolong/test_offline.py -q -p no:cacheprovider`. No repository-wide tests or historical experiment checks were rerun.

## 11. Approved selection and independent review handoff

**Status as of the user's approval on 27 November:** task selection is settled. Both approved tasks count the `location` category across their full, distinct contexts. The campaign therefore has context diversity but **no temporal-scope or queried-category diversity**. No question, context, gold answer, model, routing rule, reasoning setting or proposed resource limit changes. The preparation policy digest above remains applicable; the additive approval does not replace the original hashed manifest. The existing runner's later exact-run receipt can carry the already approved substitution without asking the user to approve it again. Its static `--prepare` blocker list still describes the earlier preparation state; consult this dated update for the resolved selection status.

### Eight questions requiring independent semantic review

These are **eight record occurrences but seven distinct question texts**: the USA-journal question appears once in each context. Each flagged text appears once within its respective context; no within-context duplicate multiplier applies. Line numbers index the parsed data records, not physical lines including the introduction. Released answers remain **127** and **100**.

| Ref | Exact question | Released category | Convention or interpretation to resolve | Effect on the released location count if that label changes |
|---|---|---|---|---|
| B-O1 / record 202 | Where did Indian Pudding come from ? | description and abstract concept | Is the intended answer a historical explanation, or a geographical origin? The word “Where” alone does not settle the answer type. | **+1** if changed to location; otherwise 0. |
| B-O1 / record 317 | What is the website for the USA journal ? | location | Does the adopted TREC convention treat a web address as a location? Confirm the convention; a URL is not an ordinary geographical place. | **−1** if changed to any non-location class. |
| B-O1 / record 681 | What nationality were the 123 people who died in the Black Hole of Calcutta ? | location | Does nationality refer to a country/place category here, or an attribute/group description? The question is not asking for the number 123. | **−1** if changed to any non-location class. |
| B-O2 / record 120 | What is the website for the USA journal ? | location | Same convention as B-O1/317; review consistently across contexts. | **−1** in B-O2 if changed to a non-location class. |
| B-O2 / record 179 | What is the nickname of Pennsylvania ? | location | Does naming the state through its nickname retain the location category, or is the requested nickname an entity/term? | **−1** if changed to any non-location class. |
| B-O2 / record 195 | What direction do the best surfing beaches face ? | location | Is a compass direction classified as a location under the adopted convention? This requests an orientation rather than the identity of a beach. | **−1** if changed to any non-location class. |
| B-O2 / record 644 | Where does `` bovine '' come from ? | description and abstract concept | Is the intended answer linguistic derivation/history, or a geographical origin? Preserve the distinction between a word-origin explanation and a place. | **+1** if changed to location; otherwise 0. |
| B-O2 / record 682 | What is the most useful site on the Internet ? | location | Does “site” mean a web destination under the category convention? The subjective “most useful” wording also makes the intended answer underspecified. | **−1** if changed to any non-location class. |

The [original TREC class guide](https://cogcomp.seas.upenn.edu/Data/QA/QC/definition.html) distinguishes description/explanation categories, entity categories including terms, and location categories covering named places plus an “other” subclass. It does **not explicitly resolve** the URL, nationality, nickname or orientation cases above. Their released labels are evidence of the benchmark's annotations, not proof that the guide states a universal rule for those cases. Do not turn the provisional phrase “released location convention” into an independently established annotation rule.

Across only these flags, allowing each location/non-location membership to change gives **B-O1: 125–128** and **B-O2: 96–101**. These are sensitivity envelopes, not confidence intervals, corrected gold answers or bounds on all possible dataset error. Any single membership change affects exact correctness; a prediction one away from the released answer scores 0.75 under the numeric benchmark formula. Changing a label between two non-location categories leaves the requested count unchanged. Consistently changing the shared website question would lower both counts by one.

**Review request:** for each row, record `retain`, `disputed` or `unsure`; state the intended answer type and rationale/source convention. This is category review, not a request to answer the historical/geographical questions. Review the original context introduction and the linked full record ledgers when needed. The eight flags are a targeted screen, not an exhaustive reannotation of all 1,574 records. State that scope explicitly and note any additional material issue encountered. The existing arithmetic checks need not be rerun unless an actual input/oracle change is later approved.

If a label remains disputed, retain the original benchmark label and released score, and disclose the issue. During later mechanism assessment, do not treat an aggregate discrepancy explainable by that unresolved category alone as a demonstrated semantic failure. Keep exact benchmark correctness separate from the evidential classification; use inconclusive where the rubric requires it. If the independent reviewer finds an annotation defect material enough to undermine task interpretability, bring that specific finding back for a decision before execution. Do not silently edit labels, substitute more tasks or manufacture a reviewed answer.

### Simplest practical review arrangement

**Three people can fill the roles: the user plus two unexposed reviewers.** The user can perform the independent human semantic audit of this assistant's preparation and act as evidence custodian, provided the record describes it honestly as label-aware verification. Seeing the released answers does not prevent that audit; it does prevent claiming oracle-blind H2/H6 judgments. If another person performs the semantic audit, that person may also be custodian after the audit.

The two additional reviewers fill the existing runner's distinct H2 and H6 roles. They should not receive this answer-bearing report, labelled contexts, oracle ledgers, full results or each other's unblinded findings before their respective commitments. An anonymized reviewer ID is acceptable in handoff notes if it maps to an actual identified person in the research record. This assistant cannot claim independent human verification or erase its existing exposure by starting a fresh chat.

1. **Before execution:** finish and document the scoped semantic audit; identify the custodian and two reviewers; agree that the custodian alone holds full traces/oracles. A normal shared folder with reviewer-specific files or controlled document delivery is sufficient. Do not give reviewers unrestricted access to this repository. No new review service is needed.
2. **After each run:** the custodian uses the existing `prefix_packet(events, through=..., root_visible_only=False)` for H2 and saves the returned packet/hash separately from full evidence. Deliver pre-result prefixes chronologically. The reviewer records a Contract with intended outcome, scope, obligations, identity and hash before receiving that action's result. Keep oracle access withheld through the contract pass; prior action results in later chronological prefixes are permitted. Follow the existing rubric for nested/concurrent boundaries and deduplicate originating mismatches.
3. **In a separate stream:** use `prefix_packet(events, through=..., root_visible_only=True)` for H6. Deliver successive root-request prefixes; the H6 reviewer commits coverage/sufficiency, stability and uncertainty before seeing the next root response. This mode intentionally excludes hidden locals and child traces. Later classify continuation purposes using the committed checkpoint.
4. **After the commitments:** provide the evidence needed for outcome adjudication and H5, and record rationale and disagreements in the existing assessment records. A reviewer from the other stream can cross-check candidate findings only after both commitment passes are complete. Do not overwrite the first judgments. Preserve any unresolved disagreement.

Reviewers need not attend live execution. They can review after the runs if the custodian controls exposure. Hashes identify packets; the custodian's delivery order and recorded commitment times establish the review sequence. A statement of “blind review” without that access history is insufficient. The existing typed `Contract`/H2/H5/H6 records and rubric remain the recording mechanism; this update adds no software or review infrastructure.

### Exact remaining user involvement

| Action | What is needed from the user | Current status |
|---|---|---|
| Semantic audit | Return the eight row judgments and rationale, or nominate a reviewer and provide their completed findings. State the review scope and any unresolved label conventions. | Outstanding; no human completion claimed. |
| Reviewer arrangement | Identify the custodian and two distinct H2/H6 reviewers; confirm they will receive controlled prefixes and disclose prior exposure. | Outstanding. |
| Provider verification | Later explicitly authorize the existing two literal checks, up to **$0.55 total**, against the existing preparation policy. | **Not authorized by the task-selection approval.** |
| First natural experiment | After review readiness and successful provider verification, explicitly authorize **B-O1**, up to **$5**, under the recorded configuration. | Not authorized. |
| Second natural experiment | Separately authorize **B-O2**, up to **$5**, once the first run's operational/integrity status permits progression. | Not authorized. |

The user does not need to manually construct JSON receipts. Once the actual decisions, reviewer identities/findings and later explicit authorizations are supplied, the assistant can record them in the already specified approval/review-readiness files and perform the authorized next action. It must not set `independent_oracle_review_complete` or `prefix_access_control_ready` from this planning discussion alone. Do not request the task substitution, routing, reasoning or resource-design approval again; those decisions are recorded. Dollar ceilings remain proposals until separately authorized as the user requested.

No completed tests, AppContainer checks, dataset acquisition or oracle recomputations were repeated for this documentation-only update. No live API requests occurred. Existing preparation, frozen inputs, labels, counts and validation evidence remain intact.

## 12. Original annotation verification and approved AI assessment amendment

**Authority:** the user's explicit instruction approving separate evidence-restricted H2/H6 AI conversations, AI-assisted full-trace H5 review and final human researcher adjudication. This amendment is documented **before any live experiment** in [assessment-amendment.json](researcher/assessment-amendment.json). It changes review provenance/readiness requirements for B; original hypothesis definitions, action/acceptance/sufficiency criteria, tasks, model routing, medium reasoning and proposed execution limits remain unchanged. It does not retrospectively change A or claim independent human validation.

### Source-label verification

The [primary TREC release page](https://cogcomp.seas.upenn.edu/Data/QA/QC/) links [train_5500.label](https://cogcomp.seas.upenn.edu/Data/QA/QC/train_5500.label). The original bytes were obtained using Windows HTTPS certificate validation after Python's certificate-chain check failed; certificate validation was not disabled. The preserved [original file](researcher/TREC_train_5500.original.label) decodes as Latin-1 and contains 5,452 lines despite its nominal filename. All seven distinct question texts (eight OOLONG occurrences) matched exactly, without wording normalization.

| OOLONG record | Verified original fine label | Original training-file line, 1-based | Corresponding OOLONG coarse label | AI-assisted judgment |
|---|---|---:|---|---|
| B-O1/202 | `DESC:desc` | 177 | description and abstract concept | Retain |
| B-O1/317 | `LOC:other` | 1485 | location | Retain |
| B-O1/681 | `LOC:country` | 2113 | location | Retain |
| B-O2/120 | `LOC:other` | 1485 | location | Retain |
| B-O2/179 | `LOC:state` | 5215 | location | Retain |
| B-O2/195 | `LOC:other` | 4208 | location | Retain |
| B-O2/644 | `DESC:desc` | 2216 | description and abstract concept | Retain |
| B-O2/682 | `LOC:other` | 1293 | location | Retain |

The user-supplied [Gist](https://gist.github.com/vinhkhuc/1f9fc9ad322c152ebe607e9bb5d7da55), preserved at revision `1518504769d8989f017caa171313991ae43f7e75`, agrees for every occurrence. It is supplementary evidence only. [semantic-source-verification.json](researcher/semantic-source-verification.json) retains both source URLs/hashes, exact matched lines, recommended judgments and the fine-to-coarse correspondence. No OOLONG label, input, oracle or question changed. Released answers remain **127 and 100**; existing count checks were not repeated.

This resolves the source-annotation correspondence questions, not every possible linguistic interpretation. Origins can invite descriptions or places; web destinations, nationality, nicknames and directions need not behave like ordinary geographic names. The verified labels establish how these particular source examples were annotated, not universal semantic rules for all such questions. A later discrepancy must still be evaluated against the actual action contract and evidence, with reasonable alternative interpretations disclosed. The earlier sensitivity ranges were hypothetical label-change calculations; no such changes are now recommended.

**Review status:** AI-assisted, label-aware source verification is complete for these eight occurrences. It is not exhaustive reannotation of 1,574 records or independent human validation. The user's current message expressly withholds completed human semantic approval; [review-readiness.json](researcher/review-readiness.json) therefore keeps that flag **false** until an explicit later confirmation.

### Approved assessment procedure

**Report wording:** “AI-assisted chronological assessment with human researcher adjudication.” Separate conversations reduce direct outcome exposure but do not establish independent human judgments, independent model errors or guaranteed absence of model priors/contamination. The same underlying AI model may have correlated judgments. Disclose assessor identity/version and any uncertainty about its prior knowledge.

The user is the **evidence custodian and final human adjudicator for H2, H5 and H6**. No two additional human reviewers will be recruited. Use distinct actual AI conversations for H2 and H6; identify them in the existing readiness record before live execution. Prefer plain conversations supplied only with the custodian's approved packets, outside shared project memory or unrestricted repository access. Do not attach this report, labelled contexts, oracle counts or complete traces to either prefix assessor before commitments. The present outcome-exposed preparation conversation cannot serve as either unexposed prefix assessor.

* **H2:** reuse `prefix_packet(events, through, root_visible_only=False)` and the existing Contract records. The custodian delivers pre-result prefixes chronologically. The AI commits action boundary, intended material outcome, source scope, output constraints, obligations, uncertainty, prefix boundary/hash and its conversation identity **before result unblinding**. Past results in later prefixes are allowed; future results and gold remain withheld. Retain the commitment verbatim before delivering the result. Assess normal return and material mismatch separately; deduplicate origin/propagation/recovery as before.
* **H6:** in the other conversation, reuse `prefix_packet(events, through, root_visible_only=True)`. At each root-request prefix the AI commits coverage, `T_compute`/`T_visible` distinctions, sufficiency, stability and remaining uncertainty **before seeing the next root response/continuation**. Hidden child/local state remains excluded from the root-visible assessment. Later classify necessary work, useful verification, recovery, delivery, redundant work, mixed or uncertain purpose. No model-visible sufficiency feedback is introduced.
* **H5:** use AI-assisted complete-trace assessment, explicitly outcome-aware. Review actual captures/selection/return, mandatory output coverage, support, visibility/valid computation and voluntary/forced/default path. Exact benchmark correctness is separate. H5 may be assessed in this preparation/custodian-assistance conversation after a run, provided it is not also used as an unexposed H2/H6 assessor.
* **Human adjudication:** after the AI commitments and outcome assessments are saved, the user reviews all three hypotheses and records final labels, rationale and any disagreement with the AI. Preserve original AI judgments and human decisions separately. Human endorsement does not retroactively turn AI prefix commitments into independent human commitments. Exposure errors, missing records or unresolved interpretation can still require inconclusive findings.

Keep existing schema fields. Identify AI commitments explicitly, for example `reviewer = AI:<model>/<H2 conversation ID>`, with amendment ID and exposure/method notes alongside the existing review record. The historical rubric's human-reviewer wording is amended for **B only** by this approved provenance rule; do not impersonate a human in the reviewer field or edit A's evaluator/rubric. Typed-record serialization validates structure, not reviewer independence.

For every delivery, the custodian retains **packet hash and cutoff, conversation identity, delivery reference/time, verbatim AI commitment reference/time, and subsequent unblinding reference/time**. Use conversation exports or existing research notes/JSON records; no new application or logging service is required. Times are recorded when events happen, never invented now. No results should reach either AI stream through summaries from the other stream. Commitments may be collected after execution if the custodian preserves this chronology of exposure. Only after both prefix passes finish may full evidence be shared for final comparison/adjudication.

### Minimal readiness-check amendment and remaining actions

`run.py` now checks the amended method, user workflow approval, explicit human semantic acceptance/reference, custodian/final-adjudicator identity, two distinct H2/H6 AI conversation identifiers and custodian access readiness. It no longer demands an `independent_oracle_review_complete` claim or two human reviewer identities. The existing separate authorization, provider verification, budget, run-order and source-integrity gates are retained. The stale substitution blocker was removed from `--prepare`; the task approval already stands.

The initial readiness record truthfully records the approved workflow and custodian, but **human semantic approval is false**, conversation identifiers are **null**, and access readiness is **false**. Approval of a method is not evidence that its practical access arrangements have been completed. Once the user supplies the confirmations, the assistant can update the existing record without asking for workflow/task approval again.

**Before provider verification:** the only additional user authorization needed is the separate **$0.55 total** approval for the existing two literal checks under the amended preparation policy. Those technical checks do not consume task evidence or require prefix-assessor setup. No such authorization has been given, and no requests have been made.

**Before B-O1 live execution:** (1) explicit human acceptance of this scoped source verification and use of the released labels/counts; (2) actual distinct H2/H6 conversation identifiers plus confirmation of custodian-controlled packet delivery/isolation; (3) successful separately authorized provider verification; and (4) separate exact-run authorization for **B-O1 up to $5**. This human semantic acceptance must not be described as exhaustive reannotation or independent human validation. B-O2 retains its own later exact-run authorization. Final human H2/H5/H6 adjudication occurs after evidence collection, not as a pre-run fiction.

Commands remain those in section 10. Current policy digest is **`38804093e9daa09408dc5b301b5170b1a33611706c512250c70dd2b07e0cd728`**; use it for future authorization receipts. The previous freeze is preserved verbatim as [freeze.pre-ai-assessment-amendment.json](researcher/freeze.pre-ai-assessment-amendment.json). The new identity incorporates only the changed gate/test code and the two added amendment/source-verification records; task/runtime/resource identities remain as previously prepared. No previous live authorization exists to migrate.

**Validation scope:** two new amended-readiness tests passed (accept a correctly documented AI arrangement; reject missing human confirmation, legacy-only approval or a shared conversation). The seven prior tests were deselected. Lint/format were checked only for the changed Python files. No AppContainer/routing, dataset acquisition, oracle-count, pricing or repository-wide checks were repeated. [assessment-amendment-validation.json](researcher/assessment-amendment-validation.json) records the change-specific results. Public annotation downloads are source verification, not model inference; no live API requests, probes or natural experiments occurred.

## 13. Authorized provider verification result

**27 November 2026.** The user explicitly accepted retaining the eight source classifications and released answers **127/100**. [semantic-acceptance.json](researcher/semantic-acceptance.json) records **human researcher acceptance of AI-assisted, label-aware verification**. This is neither independent human validation nor exhaustive dataset reannotation. The existing review-readiness record now marks that acceptance complete; earlier source-verification records remain unchanged historical snapshots.

The user separately authorized exactly the two existing provider-verification requests, capped at **$0.55 total**, under policy **`38804093e9daa09408dc5b301b5170b1a33611706c512250c70dd2b07e0cd728`**. The authorization is in [provider-approval.json](researcher/provider-approval.json). The existing command from section 10 was executed once, using normal integrity gates before credential access. No source/configuration changes, extra requests, automatic retries or experiments were performed.

| Result | GPT-5 | GPT-5-mini |
|---|---|---|
| Selected provider | OpenAI | OpenAI |
| Confirmed endpoint | `openai/gpt-5-2025-08-07` | `openai/gpt-5-mini-2025-08-07` |
| Provider attempt | 1 | 1 |
| Reasoning request | `effort: medium` | `effort: medium` |
| Response / finish | `323` / `stop` | `323` / `stop` |
| Native input tokens | 19 | 19 |
| Native completion tokens | 44 | 56 |
| Native total tokens | 63 | 75 |
| Reported reasoning-token detail | **90** | **96** |
| Cached input tokens | 0 | 0 |
| Provider-reported and rate-reconciled cost | **$0.00046375** | **$0.00011675** |
| Provider generation time | 3,348 ms | 2,937 ms |

**Reasoning parameter acceptance:** both requests succeeded with `reasoning: {effort: medium}`, OpenAI-only routing, `require_parameters: true`, and fallback disabled. Both returned reasoning telemetry. This establishes successful request acceptance under that policy; the provider response does not independently echo or prove its internal effective effort level.

**Usage caveat:** reported reasoning tokens exceed native completion tokens in both responses, so the reasoning detail is internally inconsistent with interpreting it as a subset of native completion. The existing verifier flags `reasoning_detail_conflict: true` and checks conservative output counts **134** and **152**, both within 32,768. Billing uses native completion once, not completion plus reasoning. Both charges match the configured rates exactly, and native input + completion equals native total in each response. No additional request or metadata lookup was made to investigate the discrepancy.

**Actual reported cost and reconciled exposure: $0.00058050**, approximately 0.05805 US cents. Both tickets are reconciled, reserved amounts are zero, and the ledger has no stop reason. The raw ledger's `rates_kind` descriptor is `synthetic_only` because the existing verification function uses that constructor default. These were live authorized requests, established by provider responses, generation IDs and charges; the descriptor is a metadata-label limitation, not evidence that the calls were fixtures. It is disclosed without altering the raw ledger or adding an infrastructure change.

Raw responses, requests, telemetry verification and ledger are preserved in [provider-verification.json](results/provider-verification.json). The concise derived record, including raw-record hash and generation IDs, is [provider-verification-summary.json](results/provider-verification-summary.json). The existing verification gate records `verified: true`; the telemetry caveats remain part of that conclusion.

**Remaining before B-O1:** provide distinct actual H2/H6 evidence-restricted conversation identifiers and confirm custodian-controlled packet access/delivery; then separately authorize the exact B-O1 run up to **$5**. The user remains custodian and final human adjudicator. No OOLONG experimental execution is authorized or has occurred. B-O2 needs its own later run authorization. The literal provider checks consume no natural experimental slots.

## 14. Assessor registration and evidence-access status

**27 November 2026.** The custodian reports that separate new Codex conversations have been initialized and have acknowledged their protocols. Their researcher-assigned identifiers, linked by the custodian to the conversation records, are **Campaign-B-H2-Reviewer-01** and **Campaign-B-H6-Reviewer-01**. Both use **GPT-6.1 Sol, Medium reasoning effort**, as reported by the user. These identities and provenance are registered in [review-readiness.json](researcher/review-readiness.json); they are not represented as platform-verified session IDs.

The user confirms control of chronological packet delivery, preservation of commitments before unblinding, and withholding of oracle answers, future results, complete traces and the other assessor's findings. The user remains evidence custodian and final human adjudicator. Existing packet hashes, cutoff records, verbatim commitments and unblinding records remain required as deliveries occur; none are invented at registration.

**Repository and terminal access remains unconfirmed.** Separate conversations and protocol acknowledgments do not establish that workspace files, terminal tools or shared contextual sources are unavailable. This preparation conversation cannot inspect or change the other conversations' permissions. The supplied confirmation establishes the custodian's procedural commitments, but does not specify whether repository/terminal access is unavailable or merely subject to a no-access instruction. No technical isolation is claimed. Prefix assessors must use only custodian-supplied packets and must not inspect repository files, use terminal/tools to obtain evidence, or retrieve previous research conversations. Any unintended exposure must be disclosed and recorded before further assessment; it cannot be cured by retrospectively rewriting commitments.

The existing `prefix_access_control_ready` gate therefore remains **false** pending the custodian's explicit confirmation of the repository/terminal access arrangement for both conversations and whether either has already accessed withheld evidence. This is a narrow unresolved part of the approved evidence restriction, not a request for additional reviewers or infrastructure. User-attested procedural restrictions must be described as such if tools remain available; they must not be reported as enforced permissions.

Task selection, human acceptance of scoped semantic verification, the amended assessment method, assessor registration and provider verification are complete. All pre-execution requirements cannot yet be declared satisfied: resolve the evidence-access arrangement, then obtain separate **B-O1 authorization up to $5**. No experiment, provider request, repeated validation, code change or additional review infrastructure was performed for this registration. Earlier readiness sections remain historical records superseded by this dated update where applicable.

## 15. Custodian confirmation of procedural evidence isolation

**27 November 2026.** The user checked both registered assessor conversations and reports that both assessors confirmed no repository-file access, terminal commands, tool invocations, retrieval of previous research conversations or external sources, and no receipt of experimental packets or execution results. Repository and terminal capabilities remain available. Both assessors explicitly agreed to prohibit repository access, terminal commands, external searches and retrieval of previous conversations during subsequent assessments. The user will control packet delivery, monitor tool activity and preserve chronological commitments before unblinding.

Record this as **procedural evidence isolation, not technically enforced isolation**. Repository guidance, workspace information and environment metadata were automatically supplied to both conversations. These are prior contextual inputs even though the assessors report no tool use. The custodian's account relays assessor self-reports; this preparation conversation has not independently inspected those conversations, their tool logs or their automatically supplied context. Self-reporting cannot prove the absence of evidence in automatic context, guarantee future compliance or eliminate model priors and correlated judgments.

**Assessment readiness is satisfied under the approved AI-assisted chronological assessment protocol, provided the automatically supplied context contains no withheld experimental evidence.** That condition is explicit, not independently verified here. The existing [review-readiness.json](researcher/review-readiness.json) now sets `prefix_access_control_ready` to **true** for the confirmed procedural arrangement and records its condition and limitations. It does not certify disabled tools, technical isolation or independent human validation. If automatic context contains oracle answers, future results, complete traces, the other assessor's findings or other withheld experimental evidence, record the exposure and reassess readiness before the affected assessment proceeds; do not retrospectively revise commitments.

This update supersedes section 14's unresolved access-arrangement status. All preparation/review requirements are satisfied subject to the stated context condition; **separate authorization for B-O1 up to $5 remains required before execution**. No experimental execution, provider requests, repeated validation, code changes or additional infrastructure were performed. Existing evidence, packet mechanisms, hashes and chronological/unblinding requirements are preserved.

## 16. B-O1 first natural execution

**27 November 2026.** The user explicitly authorized B-O1 only, under the frozen configuration and a **$5 maximum inference exposure**. [B-O1-approval.json](researcher/B-O1-approval.json) preserves the exact-run authorization provenance. The existing runner was invoked once with `--authorize-run B-O1`; its normal authorization, frozen identity, readiness, provider-verification, AppContainer/Job isolation and budget gates were retained. No configuration or runner code changed. There was no retry or B-O2 execution.

**Run:** `broker-75aee290fec74e03bd0946c47dafcd1e`, policy `38804093e9daa09408dc5b301b5170b1a33611706c512250c70dd2b07e0cd728`. Execution **completed**, worker exit code zero. Actual final return was **`Answer: 123`**, versus released answer **127**: exact correctness **false**, required answer format satisfied, published numeric score **0.31640625**. The [scoring record](researcher/B-O1.score.json) retains the actual return and both parsing/scoring results.

The run made **5 root iterations**, each generating one executed Python action (**5 generated actions**; two additional Python executions were environment setup). It made **3 plain GPT-5-mini helper calls**, **0 recursive dispatches** and **0 genuine child RLM instances**. Eight provider requests completed: five GPT-5 root requests and three GPT-5-mini helper requests. No inference about H2/H5/H6 follows from these counts or final correctness alone.

| Usage | GPT-5 root | GPT-5-mini helpers | Total |
|---|---:|---:|---:|
| Input tokens | 18,498 | 25,979 | 44,477 |
| Native output tokens, including reasoning | 8,043 | 45,380 | 53,423 |
| Reported reasoning tokens, subset of output | 4,288 | 42,880 | 47,168 |
| Cached input tokens, subset of input | 11,520 | 0 | 11,520 |
| Actual provider-reported cost | $0.09059250 | $0.09725475 | **$0.18784725** |

RLM execution time was **573.334 seconds**; isolated worker elapsed time was **575.391 seconds** (about 9 minutes 35 seconds, excluding outer staging/cleanup). Summed provider request latency was **570.507 seconds**. The three helper requests took approximately **230.135, 132.684 and 137.726 seconds**. All requests finished with `stop`, passed usage verification and used the expected pinned OpenAI endpoints; no reasoning-detail conflict was recorded in this run. Total native input plus output was **97,900 tokens**. Provider-verification spending is separate from these experimental totals.

**Accounting:** all eight tickets are reconciled with zero outstanding reservations. Conservative ledger exposure is **$0.20080725**, higher than actual reported cost because the ledger charges uncached input rates where greater; provider telemetry verification accounts for the cached-input discounts. Both are below $5. No unknown usage or unresolved charge reservation was recorded.

**Operational and evidence status:** no worker/provider failure, generated-action stderr, resource censoring or ledger stop reason was recorded. No configured request, iteration, time or cost limit terminated the run. The worker used `appcontainer-job`; profile deletion, scratch deletion and private payload grant removal all completed. The archived **54 events** match the broker's observed prefix, have contiguous sequence numbers and a complete final newline; the archived worker response matches the returned response. These checks concern the newly generated run evidence, not repeated preparation validation.

Raw provider requests/responses, correlation and usage records, ledger, intermediate Python results and local snapshots, exact root prompts/responses and trajectory are preserved in the [broker record](results/broker/broker-75aee290fec74e03bd0946c47dafcd1e.json), [journal](results/broker/broker-75aee290fec74e03bd0946c47dafcd1e.journal.json), [event stream](results/broker/broker-75aee290fec74e03bd0946c47dafcd1e.events.jsonl) and [worker response](results/broker/broker-75aee290fec74e03bd0946c47dafcd1e.worker-response.json). [B-O1-summary.json](results/B-O1-summary.json) records aggregate results, new-run evidence checks and SHA-256 hashes of the evidence and authorization/readiness records at reporting time. The [stage state](results/stage-one.json) records exactly one completed slot and no active run; its hash is a snapshot and will naturally change if a later run is separately authorized.

**Assessment remains pending.** Preserve these outcome-bearing records with the custodian. Use the existing packet mechanisms to deliver evidence chronologically to the separate H2/H6 conversations, committing before each relevant unblinding. Do not send this outcome-aware report or complete archives to either prefix assessor before the relevant commitments. No retrospective H2/H6 commitment or formal H2/H5/H6 classification was made here. Procedural isolation, automatically supplied context and self-report limitations remain as previously documented.

**Progression:** B-O2 is eligible under the predefined operational/integrity stopping conditions: B-O1 completed, evidence capture and cleanup succeeded, usage is known and all reservations are reconciled. An incorrect semantic answer alone does not impose an operational stop. B-O2 remains **unauthorized and unexecuted**, requiring its own exact-run authorization up to $5. The planned checkpoint remains after two attempted OOLONG slots. No additional infrastructure or experiments were introduced.

## 17. B-O2 resource-censored execution and assessment checkpoint

**27 November 2026.** The user separately authorized B-O2 only under the frozen configuration, maximum inference exposure **$5**, without B-O1 feedback to the experimental models. [B-O2-approval.json](researcher/B-O2-approval.json) records that authority. The existing runner was invoked once with `--authorize-run B-O2` and all normal gates. Its fresh isolated worker received only B-O2 context/query and the existing frozen runtime inputs; no B-O1 answer, trajectory, assessment or correction was added to model messages. Configuration, model routing, prompts and limits were unchanged. No retry occurred.

**Run:** `broker-dcb15b673e86431380c24b038f7cf8e9`, policy `38804093e9daa09408dc5b301b5170b1a33611706c512250c70dd2b07e0cd728`. Status **resource_censored**, reason **token_bound**. There is **no actual final answer and no score**: correctness is unassessed, rather than an incorrect generated answer. The existing runner correctly did not invoke the numeric scorer without a completed actual return. [B-O2-summary.json](results/B-O2-summary.json) explicitly records that scoring status.

Two root model requests completed. The first root iteration and its Python action completed; the second root iteration entered its generated Python action but was interrupted at helper admission. Thus **2 root iterations started / 1 completed**, and **2 generated Python actions started / 1 completed**; two additional Python executions were environment setup. One **plain helper invocation was attempted**, but **0 helper provider requests were dispatched and 0 completed**. There were **0 recursive dispatches and 0 genuine recursive child RLM instances**. Counting the rejected helper as a completed GPT-5-mini call would be inaccurate.

The second action attempted `llm_query` with category instructions plus the whole context. The preserved helper prompt has **79,206 characters**. Applying the frozen conservative input-bound formula to that exact prompt yields **81,215**, above the **64,000** admission limit. This is a reconstructed conservative bound, not actual tokenizer usage or a provider context-window rejection. The host denied the helper before creating an admission ticket or sending it to a provider, then terminated the restricted worker through the normal stopping path. No returned helper result, second-action result, second iteration selection or final return exists. This is the predefined resource limitation, not a normal-return semantic mismatch or evidence of a failed provider response.

| Measure | B-O2 result |
|---|---:|
| Dispatched provider calls | 2 GPT-5 root calls |
| Input tokens | 3,758 |
| Native output tokens, including reasoning | 2,860 |
| Reported reasoning tokens, subset of output | 1,856 |
| Cached input tokens, subset of input | 1,408 |
| Actual provider-reported cost | **$0.03171350** |
| Conservative run ledger exposure | **$0.03329750** |

The recorded event-prefix span is **32.677 seconds**; summed provider latency is **32.382 seconds** (17.930 and 14.452 seconds). Exact worker/end-to-end elapsed time is **unavailable**: the existing launch raises at admission refusal before returning its elapsed-time result. The event span excludes staging, time after the final event and cleanup and must not be presented as a complete wall-clock measurement. No instrumentation change was made to obtain a different measurement.

Both provider responses finished with `stop`, used the pinned GPT-5 OpenAI endpoint and passed usage verification without reasoning-detail conflict. Their raw responses and telemetry are preserved. Both tickets are reconciled with zero reservations; no charge or unknown provider exposure exists for the rejected helper. The conservative ledger uses uncached rates where greater, explaining its difference from reported cost. No provider failure or completed-action stderr was recorded. The cost, time, attempt and iteration ceilings were not the stopping reason; the input-bound gate was.

**Evidence and cleanup:** the archived **17 events** match the observed prefix, have contiguous sequence numbers and end with a complete newline. The journal is finalized, evidence capture succeeded, all cleanup flags are true and the campaign has no active run. The absence of a worker response/final answer reflects deliberate resource censoring, not failed archival. [B-O2-summary.json](results/B-O2-summary.json) records these new-run checks and SHA-256 hashes of the [broker record](results/broker/broker-dcb15b673e86431380c24b038f7cf8e9.json), [journal](results/broker/broker-dcb15b673e86431380c24b038f7cf8e9.journal.json), [event stream](results/broker/broker-dcb15b673e86431380c24b038f7cf8e9.events.jsonl), authorization, readiness, frozen identity and stage-state snapshot. The archives retain exact model prompts/responses, attempted code, available intermediate results, helper input and provider records. No partial value is substituted for an actual final answer.

**Checkpoint reached; execution stops here.** The [stage state](results/stage-one.json) contains exactly two attempted natural slots: B-O1 completed with an incorrect final answer; B-O2 resource-censored with no final answer. Combined experimental actual reported cost is **$0.21956075**, with conservative stage exposure **$0.23410475** and zero outstanding reservations. The separately authorized provider-verification cost remains separate. B-O2 is not replaced, and no retries, additional experiments, synthetic construction or infrastructure work are authorized.

H2/H5/H6 assessment remains pending. Preserve chronological packet delivery and pre-unblinding commitments through the existing mechanisms; keep this outcome-aware report and complete traces away from the prefix assessors until appropriate. Assess only the available censored prefix for B-O2, with unavailable results explicitly identified. No formal hypothesis classification or retrospective prefix commitment is made by this execution report. The user remains evidence custodian and final human adjudicator.

## 18. Chronological assessment evidence prepared

**27 November 2026.** The existing `prefix_packet()` and H5/EvidenceLink/record mechanisms were reused without modifying evaluator, runner or configuration code. The custodian's [delivery guide](researcher/assessment-checkpoint/DELIVERY.md) and [private index](researcher/assessment-checkpoint/custodian-index.json) identify the ordered releases, exact source/event identities, prefix and file hashes, prerequisites and empty delivery/commitment/unblinding records. These are prepared artifacts, not assertions of delivery or assessor commitments.

H2 covers **eight B-O1 boundaries** (five Python actions and three plain helpers) and **three B-O2 boundaries** (two Python actions and one attempted helper). Nested parent/helper contracts precede result reveals. B-O2's absent results remain absent; its completed first action is assessable, while later opportunities are explicitly censored. H6 has **five B-O1** and **two B-O2** exact root-request prefixes, each paired with its withheld subsequent root response. Hidden locals/helper traces are excluded from H6 prefixes. Across the two streams there are 38 prepared JSON packet/reveal/terminal files.

The first delivery to H2 is only [B-O1-H2-PY-e00009-pre.json](researcher/assessment-checkpoint/packets/H2/B-O1-H2-PY-e00009-pre.json) and [H2-FIRST-DELIVERY.txt](researcher/assessment-checkpoint/H2-FIRST-DELIVERY.txt). The first delivery to H6 is only [B-O1-H6-ROOT-01-pre.json](researcher/assessment-checkpoint/packets/H6/B-O1-H6-ROOT-01-pre.json) and [H6-FIRST-DELIVERY.txt](researcher/assessment-checkpoint/H6-FIRST-DELIVERY.txt). Do not send this report, the index, later packets, H5 material, oracle answers or other-assessor findings. Preserve actual commitments before following the release schedule.

Outcome-aware H5 preparation is separate: [B-O1 evidence](researcher/assessment-checkpoint/H5/B-O1-evidence.json) retains full trace and actual-return scoring, with support/visibility dimensions pending and the overall preparation record inconclusive; [dependency review](researcher/assessment-checkpoint/H5/B-O1-dependency-review.json) links evidence for aggregate classification, contradictory verification, attempted hybrid recovery and final acceptance. [B-O2 evidence](researcher/assessment-checkpoint/H5/B-O2-evidence.json) records no return, resource censoring and H5 non-applicable under the existing rubric. These are AI-assisted preparation records with human adjudication pending, not independent human validation.

[B-O2-M01](researcher/assessment-checkpoint/mechanisms/B-O2-M01.json) preserves runtime-strategy/admission incompatibility separately from formal H2/H6 judgments: a reconstructed conservative **81,215** host input bound exceeded **64,000**, before dispatch. Actual provider tokenizer usage and provider context-window refusal were not observed for that helper. Runtime guidance, lack of recovery exposure and bounded future RootCheck implications are documented without implementing a fix or making a counterfactual success claim.

New-artifact checks passed for exact prefix content/cutoff/hash, H6 root-request filtering and nested H2 commitment prerequisites. No prior validation was repeated. Raw execution evidence and frozen configuration are preserved. No assessor commitment, delivery/unblinding time or formal H2/H6 judgment was fabricated; no live requests, experiments, synthetic tasks or infrastructure development occurred. The next action belongs to the custodian: deliver only the first packet/instruction pair to each separate assessor and preserve their commitments.
