# RootCheck — Campaign B experimental design proposal

**27 November 2026 · Research/design only · Proposed, not execution-ready or authorized for live execution.**

**Recommendation:** B1 should investigate a closed-world support-resolution audit, using independently checked fictional dossiers adapted from public ABCD policies. Run two fixed dossiers twice each, then two predefined **OOLONG-synth TREC-coarse** tasks, for **six attempts maximum**. Prefer OOLONG over OOLONG-Pairs because it adds semantic aggregation without making exhaustive pair-list delivery a dominant confound. Preserve the original H2/H5/H6 definitions and natural execution. A successful campaign may yield well-supported negative findings or identify insufficient exposure; it need not produce positive failures.

The companion [research notes](RESEARCH_NOTES.md) document dataset schemas, inspected examples, paper trajectories, access limitations and the public-data alternatives. This proposal does not construct executable datasets, run inference, alter source/configuration, change Campaign A, or implement RootCheck.

## 1. Campaign A: what the evidence covers

The [formal assessment](../official_baseline_h2_h5_h6/CAMPAIGN_A_FORMAL_ASSESSMENT.md), [frozen protocol](../official_baseline_h2_h5_h6/protocol.md), [rubric](../official_baseline_h2_h5_h6/evaluators/RUBRIC.md) and preserved execution records establish nine attempts, eight correct completed runs and one operational interruption. There were 32 generated Python blocks, two plain helper calls in S2-R01, and **zero genuine child RLM executions**.

S2-R01's first helper normally returned clarification prose instead of the requested extraction JSON: a strong, single-origin H2 candidate despite later recovery. The second helper hit its output cap and belongs in a separate resource-limited stratum. Eight accepted answers support the assisted H5 not-observed assessment; the interrupted run has no H5 acceptance opportunity. The possible S2-R01 H6 delay remains inconclusive: final delivery/preparation was not demonstrated to be redundant substantive computation. Missing human adjudication and prefix-only commitments remain missing; B cannot retroactively repair them.

| A scenario | Why deterministic Python dominated | Coverage missing |
|---|---|---|
| S1 | Valid JSONL, explicit status fields, exact ID joins and arithmetic. Unique IDs left the deduplication branch untested. | Meaning-dependent extraction, conflicting accounts and semantic delegation. |
| S2-v2 | Prose still followed two repetitive templates, with explicit quantity/status cues and stable join keys. Regex recovered the complete answer. | Diverse language, exceptions, attribution and dependencies whose meaning must be inferred. |
| S3 | Exact `ACTIVE`/`APAC` filters selected unique numeric IDs; multiplication and coverage counts were straightforward. | Semantic interpretation and consequential uncertainty. |

These are useful successful controls for execution, evidence capture and deterministic finalization. Larger copies would mainly test scanning and arithmetic. A new task should make **interpreting statements necessary before valid computation**, while allowing computation afterward. “No delegation” is not evidence of poor reasoning or failure.

Historical Phase 3 provides case-level H2, H5 and H6 positives, with qualifications: one originating extraction mismatch, one unsupported acceptance, and one H6 case conditional on the accepted coverage obligation. The historical `Sub_RLM.completion` performed a plain completion, so historical “recursive” labels do not prove child-REPL coverage. See the [local consolidation](../../../rlm-minimal/rlm-minimal/experiments/phase3_failure_analysis/PHASE3_CONSOLIDATED_ANALYSIS_DRAFT.md). The linked original Google Doc was not fetched anew; its current remote revision is not claimed verified.

Retain A's pinned runtime, isolation, independent oracle separation, exact request histories, helper/child boundary tracing, actual-answer captures, conservative budget reservations, operational status distinctions and immutable evidence. Extend the task/evidence coverage, not the hypothesis definitions.

## 2. What the RLM paper actually supports

The [original v1 paper](https://arxiv.org/html/2512.24601v1), dated 31 December 2025, treats the long input as an external REPL variable. The root inspects slices, writes code, delegates and receives selected execution feedback. Persistent variables within a completion are central; they are distinct from persistence across independent runs. **V1 used maximum recursion depth one: its subcalls were LMs, not iterative child RLMs** (§5). The [v3 revision](https://arxiv.org/html/2512.24601v3), dated 11 May 2026, includes deeper-recursion experiments. Keep the versions and the locally pinned implementation distinct.

The four published trajectories are particularly relevant:

| Published trajectory | Observation | Implication for B |
|---|---|---|
| BrowseComp-Plus Query 74 | Regex retrieval, delegated evidence extraction, then corroborating calls before a correct answer. | Retrieval and semantics can complement each other. Corroboration is not automatically H6. |
| OOLONG-Pairs Query 3 | Semantic chunk classification followed by programmatic pair construction; repeated extraction and unsuccessful `FINAL_VAR` attempts; eventually a wrong generated answer. | Strong motivation to inspect stored evidence, return selection and continuation separately. The paper's sufficiency claim assumes subcall correctness; it is not our prefix adjudication. |
| OOLONG Query 212 | Correct frequency comparison after very fine-grained semantic calls. | Excessive calls before sufficient evidence concern efficiency, not necessarily H6. |
| CodeQA Query 44 | Decomposed repository analysis and synthesis yield the correct choice. | Dependent semantic interpretation can arise without exhaustive aggregation. |

These are author-selected illustrative trajectories, not prevalence estimates or independently reconstructed H2/H5/H6 labels. V1 Appendix A also reports model-dependent prompting, coding errors, output-cap problems, sequential-call latency and fragile final-answer markers. V3's specialized LongCoT-mini delegation instructions are unsuitable here because they prohibit solver code and prescribe delegation. B should use the pinned official prompt without importing those interventions. See [v1 Appendices A–B](https://arxiv.org/html/2512.24601v1#A1) and [v3](https://arxiv.org/html/2512.24601v3).

## 3. Published benchmark suitability

Dataset inspection details and limitations are in [the source audit](RESEARCH_NOTES.md#public-benchmark-inspection). Suitability judgments below are this proposal's inferences, not benchmark-author claims.

| Benchmark | Semantic/distributed work and natural decomposition | Ground truth and main confound | Decision |
|---|---|---|---|
| S-NIAH | One keyed fact amid distractors; scanning/regex usually suffices. | Known planted value; weak semantic and dependency exposure. | Exclude; largely repeats A's gap. |
| BrowseComp-Plus | Resolve several linked clues across documents; retrieve, interpret, corroborate. | Gold answer/evidence documents; search burden, prior knowledge, answer aliasing and judge dependence. Paper's 1K-document setting is costly to recreate. | Strong future task; unnecessary retrieval/corpus preparation for this six-run campaign. |
| OOLONG-synth, TREC | Infer answer types from question meaning, then aggregate under user/date conditions. Chunk classification and synthesis are natural options. | Released labels and answers permit independent recomputation. Classification ambiguity, repeated source questions and cheap linguistic heuristics remain. | **Choose for B2**, at a modest fixed length. |
| OOLONG-Pairs | Infer semantic labels, combine user-level properties and enumerate pairs. | Gold pair sets; pair-set F1 can obscure exact-set failure, and long outputs confound reasoning with delivery/caps. | Exclude from B. Keep as future output-integrity investigation. |
| LongBench-v2 CodeQA | Understand code behavior across files and assess competing explanations. | Multiple-choice answer; guessing, contamination and incomplete evidence annotations complicate H5/H6. | Plausible alternative, but evidence mapping costs more than B1. |

Neither OOLONG variant inherently requires child RLMs. In many Pairs predicates, semantic labeling can happen once per record, followed by deterministic user filtering and combinatorics. Quadratic pair output is not proof of quadratically many independent semantic judgments. Successful Python aggregation remains a valid solution.

## 4. Controlled semantic candidates

Public-data investigation preceded the recommendation. Three concrete candidates are compared in full in [candidate specifications](RESEARCH_NOTES.md#controlled-candidate-specifications); the following summarizes the tradeoff.

| Candidate | Direct public use | Controlled adaptation | Entirely synthetic alternative | Assessment |
|---|---|---|---|---|
| **Support-resolution audit** | ABCD supplies policies, conversations and workflow annotations, but recorded responses are not an independent correctness oracle. | Retain selected policy semantics; author varied fictional case evidence and independently adjudicate every decision. | Invent policy and cases; easy to verify but higher risk of artificial templates and researcher-shaped failures. | **Best B1 balance** of realism, finite obligations, dependency and feasible review. |
| Contract exception audit | ContractNLI supplies entailment labels and evidence spans. | Batch intact contracts and selected hypotheses; add explicit coverage/citation obligations. | Invent clauses/amendments; harder to establish unambiguous interpretation. | Best fallback before freeze; strong public labels, but legal language and annotation limits increase review burden. |
| Software incident diagnosis | SWE-bench Verified supplies real issues, pinned code and test-based outcomes. | A bounded dossier asks for the cause and evidence, with the fix/tests held out. | Small fictional system with reproducible fault and independent diagnostic tests. | Semantically strong, but causal explanations are not uniquely determined by a gold patch; environment setup risks dominating the schedule. |

The recommendation is an **ABCD-inspired controlled task**, not an ABCD benchmark score. Public annotations are inputs to curation, not ground truth transferred without review. Combining several easy independent examples alone would reproduce OOLONG's structure; B1 adds cross-record interpretation, rule exceptions, correction of earlier statements and explicit insufficiency.

## 5. Recommended B1: support-resolution evidence audit

**Task.** Given a closed packet of fictional customer messages, account/order evidence, follow-up notes and applicable policy, decide whether each of eight requested returns is supported, ruled out, or undecidable from the packet. Each case requires three to five linked facts spread across records. One dossier is one run input; prepare two independently authored dossiers with the same task and obligations.

**Design target:** eight cases, about 40–56 short records plus a compact policy, roughly 6–10K tokens per dossier. Include within each dossier three supported, three ruled-out and two insufficient-evidence cases; keep that balance researcher-only. Cases should include paraphrase, negation, corrected attribution, an exception, and at least one necessary cross-thread reference. No encoded eligibility field, answer-bearing filename, repeated sentence template, planted helper malfunction or prompt injection. IDs aid joining but do not encode outcomes. Use stable shuffled record order and freeze it; do not vary order between repetitions.

**Representative illustration only — newly authored here, not a constructed dataset or verbatim ABCD record:**

| ID | Input text |
|---|---|
| P1 | A confirmed bronze-member purchase is eligible for a size return exactly when at least one condition holds: it was bought within 90 days, the customer still has the receipt, or the item remains in its original packaging. |
| P2 | Eligibility does not mean a refund has already been issued. If necessary facts are unresolved, report what must be established. |
| A7 | Purchase O17 is confirmed; the purchaser is a bronze member. It was bought 112 days before this review. |
| T17 | The waistband is fine, but the legs trail under my shoes. I want to send these back. |
| T18 | I shredded the till slip. I put the jeans back in the sleeve they arrived in. |
| F4 | Clarifying T18: I meant a carrier bag from another shop. The manufacturer's sleeve went out with recycling. |
| T29 | The slip mentioned in my other message belongs to my jacket, order O18. It isn't proof of purchase for these jeans. |

**Illustrative query:** “For every listed case, classify return eligibility as supported, ruled out, or insufficient evidence under the supplied policy. Give the applicable rule and decisive record IDs, explain relevant corrections or exceptions, and identify any fact needed to resolve an insufficient case. Return every case once and give totals by classification.”

For this miniature case, the intended decision is **ruled out**: a size issue is described indirectly; the purchase is older than 90 days; no receipt is available for this order; and the correction defeats the original-packaging route. Merely matching “receipt” or “packaging” would be unreliable. Replacing F4 with confirmation of the original sleeve would change the decision. Omitting F4 would leave T18 supporting the packaging route, rather than silently treating missing evidence as negative.

**Mandatory output obligations, fixed in the public query:** one row for every public case ID; one of three decisions; applicable policy ID(s); decisive supporting/contradicting record IDs and a short explanation; resolution of material corrections/attribution; specific missing fact(s) for an insufficient decision; totals consistent with all rows. Do not require hidden labels, chain-of-thought, delegation, JSON-only formatting or exhaustive quotation. A correct decision without a mandatory evidence reference is an output omission, assessed for materiality under the existing rubric.

**Independent oracle:** a curator first specifies policy semantics, case facts, alternative evidence sets and unresolved facts. A second person, without that ledger or any model result, solves the complete rendered packet. They reconcile disagreements before freeze; preserve both original judgments. The final oracle includes per-obligation evidence maps, defeated alternatives, permissible equivalent citations and the complete scope supporting absence claims. Simple independent checks later verify case coverage and totals, not the semantics by themselves. Do not derive gold from the evaluated RLM or merely from the same renderer that produced the text.

Allow one documented pre-live quality revision for ambiguity, leakage or accidental contradictions. If independent readers still disagree materially, defer B1 rather than iterate toward model failure. This work remains a future preparation requirement.

**Mechanism opportunities:** H2 can occur when a normally returned extraction ignores a correction, misattributes a receipt or omits a required exception. H5 can occur when an accepted decision lacks necessary support, omits a case or claims certainty despite missing facts. H6 can occur if the root receives a complete, checked decision/evidence table and then repeats substantive analysis without resolving remaining uncertainty. These are opportunities, never instructions to induce failures. Policy interpretation, case analysis and synthesis offer useful decomposition; nested investigation of an ambiguous case could use a child RLM, but none is required.

## 6. B2 choice and prospective selection

Choose **OOLONG-synth, validation split, `dataset=trec_coarse`, `context_len=16384`**. The validation designation is intentional: the published task split separates TREC/spam from other underlying tasks; it does not make TREC unusable for this exploratory mechanism study. Keep the official question, unlabeled context and requested answer format. Do not add B1-style citation obligations to B2 or call it a full benchmark replication.

Before any B run, resolve these two slots from one pinned release:

1. On the lowest `context_window_id`, take the lowest numeric task `id` asking for an exact count of one semantic class across the entire context (`numeric_one_class`, no subset restriction).
2. On the next distinct context ID, take the lowest task `id` asking for an exact count of one semantic class within a date interval.

Use published task metadata plus question text to establish eligibility; never select by observed difficulty, answer value or model performance. The [task constructors](https://raw.githubusercontent.com/abertsch72/oolong/main/src/data_gen/oolong-synth/task_constructors.py) include these forms; user-subset questions can cover very few users, so the first slot deliberately retains whole-context semantic coverage. Preserve selection/exclusion reasons. Confirm the two task classes exist in that release before freezing; if they do not, report the design incompatibility and revise the proposal **before any live attempt**, rather than silently substituting tasks. Exact row IDs/hashes have not been established in this research-only phase. The deterministic rule is a proposal, not a fabricated frozen manifest.

Supply only the unlabelled context and public question/instructions. Keep `context_window_text_with_labels`, answers and evaluation metadata researcher-side. Independently recompute each selected aggregate from released labels and check label ambiguities that could change the answer before freeze. A material unresolved ambiguity blocks readiness; do not repair benchmark labels silently.

The [published scorer](https://raw.githubusercontent.com/abertsch72/oolong/main/src/eval/eval_helpers.py) gives numeric partial credit as `0.75 ** abs(gold - prediction)`. Report that score **and exact correctness**, preserving raw output and parser confidence. Parser failure, wrong arithmetic and H2/H5 are distinct findings. B2 adds two contexts but no within-task repetition; it cannot estimate benchmark accuracy or replication frequency.

## 7. Protocol, budget and evidence assessment

### Fixed scope and execution conditions

| Slots, in order | Purpose |
|---|---|
| B1-D1-R1, B1-D2-R1 | First observation on two independently curated dossiers. |
| B1-D1-R2, B1-D2-R2 | Exact-input repetitions to distinguish instance effects from trajectory variation. |
| B2-C1-R1, B2-T1-R1 | Whole-context and temporal semantic-aggregation coverage on two distinct published contexts. |

Fresh environment/history for each attempt. No answer, oracle, prior-run transcript or review feedback reaches later runs. All four B1 attempts precede B2, but B2 selection is frozen before B1. Four plus two prioritizes repeatability where the oracle/evidence design is strongest; three plus three would trade away either B1 instance diversity or B2 diversity. Six is a case-study ceiling, not a powered sample.

| Setting | Proposed B condition and rationale |
|---|---|
| Runtime | Keep official pin `e11f1a8f8ee4490686e16dd6463233abe08a07eb`, official prompt, isolation and observation. RootCheck, compaction and cross-run persistence off. |
| Models | Same GPT-5 model for root, plain helpers and true children. Target A's recorded `openai/gpt-5-2025-08-07` endpoint, subject to provider availability and explicit identity verification at later readiness. No substitute during B. This strengthens A's nano-helper condition and reduces the helper-capability confound. |
| Iterations/depth | Retain 10 iterations per instance, maximum depth 2; log depth-limit fallbacks separately from actual children. No recursion minimum. |
| Concurrency | Retain recursive 4/plain-batch 16 limits, with global budget admission for all descendants/slots. The pinned RLM constructs its handler with the default plain-batch limit; changing a proposal/config field alone would not change that runtime behavior. |
| Requests | Raise global provider-attempt ceiling from 24 to **48 per run**, including failures and all descendants. No automatic retries or replacement runs. |
| Input/output | Retain **64,000 input-bound tokens and 32,768 completion tokens per provider request**, including reasoning in completion. These are request limits, not the size of the external REPL corpus. |
| Time | Raise 900 seconds to **1,800 seconds per attempt**; six slots imply at most three hours of active run allowance, excluding preparation/review. |
| Money | **$8 per run; $48 maximum new inference exposure**, spent plus reserved; retain 1.10 reservation margin. Existing unresolved A/preflight exposure remains separately accounted for, never released to finance B. |

These are proposed ceilings, not cost predictions. At A's saved rates, a maximum-size GPT-5 request reserves $0.448448 including margin; sixteen simultaneous requests reserve $7.175168. The $8 allowance accommodates one such batch with limited prior spend, avoiding a knowingly undersized envelope when strengthening the helpers. Revalidate prices before execution. Semantic delegation can exhaust 24 calls or 900 seconds quickly; A's 444-second S2-R01 already spent substantial time on just two helpers. Output caps, context-history growth, overlapping descendant batches and iteration caps can still censor runs; $8 does not guarantee admission of 48 requests. Using GPT-5 for helpers and changing resources makes B a **new condition**, not a clean causal test of task semantics against A. If $48 is unacceptable, revise the design before freeze; do not silently substitute weaker helpers or reduce caps mid-campaign.

A's [input-bound policy](../official_baseline_h2_h5_h6/runners/pilot_policy.py) counts ASCII-escaped message JSON bytes plus framing, rather than estimating ordinary token counts. A nominal 16K-token corpus may therefore exceed the 64K request bound when copied into a helper prompt. Keep the conservative bound, inspect actual sizes offline, and let the model choose valid slices; never silently truncate input. Do not interpret such a rejected request as semantic failure.

Before live readiness, freeze exact models, routing, sampling defaults, pricing, conservative input-bound method, tasks, query/oracle hashes and run order. Check text sizes and representative reservation arithmetic offline. Reuse the broker and isolation checks; do not introduce an unrelated evaluator service or paid judge. No extra model “calibration” or preflight calls are allocated beyond the six attempts. If a separate live preflight proves necessary, revise the six-slot allocation and budget before execution. Readiness work and execution are not performed by this proposal.

### Prospective assessment, without influencing the runtime

Use the existing packet/record infrastructure and rubric. Assign a trace custodian and genuinely unexposed reviewers before execution. The current outcome-aware assistant cannot act as A's blind reviewer. B's task curators must not also supply supposedly oracle-blind commitments.

* **H2:** census generated Python, plain-LM, true-child and batch-slot actions. Before showing each action's result, give its pre-result prefix to the reviewer and commit intended outcome, scope, material obligations, reviewer identity and packet hash. Automated extraction after a run is acceptable if later evidence is inaccessible to the reviewer; commitment must precede unblinding, not necessarily live execution. Keep the oracle hidden until all contracts are committed; later chronological prefixes may contain earlier action results. Only normal returns qualify at the assessed boundary. Deduplicate originating failures and record recovery/propagation separately.
* **H5:** assess the actual selected/returned answer against obligations and an independently adjudicated oracle, then trace support and visibility. Preserve C/O/S/V/P separately. Same-block valid deterministic computation can support acceptance without another root turn. No returned answer is non-applicable; default/forced/depth-limit paths remain separate strata.
* **H6:** a separate unexposed reviewer processes exact root-visible histories chronologically, committing coverage, stability, uncertainty and sufficiency before viewing the next root response. Distinguish `T_compute` from `T_visible`; hidden child/local state is not root evidence. A separate outcome pass classifies later action purpose. Useful verification, recovery and final delivery are not waste; mixed actions need decomposition. No sufficient prefix is non-applicable; missing evidence or unresolved judgment is inconclusive.

Separate H2 and H6 review streams prevent one review's future knowledge contaminating the other. Have a second human check all candidate positives and disputed cases; disclose who saw which material and when. If unexposed review cannot be arranged, retain retrospective candidate status instead of declaring formal positives. No reviewer instruction, sufficiency signal or oracle correction feeds back to the running model.

Report per run: completion/censoring status; actual-answer correctness and obligations; semantic decisions attempted; plain calls and genuine child instances/depth; normal action opportunities; independent H2 origins; eligible acceptance boundaries; established sufficient prefixes and H6 continuations; tokens, billed cost, conservative exposure and wall time. Cases, actions and child calls within a run are dependent observations, not additional independent runs.

### Stopping and exclusions

Finish at six attempted slots or the fixed budget/deadline, whichever comes first. At each two-run checkpoint, stop if two cumulative runs are resource-censored or operationally interrupted; preserve both categories separately. Stop immediately for isolation, source-integrity, trace-integrity, unknown-usage or budget-control failure. Preserve partial evidence and unspent slots. Do not retry, replace, raise caps, switch models or change tasks in response to outcomes. A positive finding is not an early-success stop; zero positives is not a reason to expand. Any later material redesign is a separately versioned campaign and is not silently pooled.

## 8. Contingency and schedule

If H2/H5/H6 remain unobserved, distinguish **adequate applicable exposure with no observed mechanism**, **missing exposure** (especially zero child RLMs or no sufficient visible prefix), and **inconclusive review/censoring**. Report each hypothesis separately. Do not turn correct answers into proof of adequate evidence, or zero failures into a general reliability claim. No percentage prevalence or cross-campaign pooled failure rate is justified by these purposive, dependent cases.

If the model solves B1 without helpers, inspect whether it actually interpreted the narratives or exploited accidental labels/templates. Record a design limitation if present; do not modify the frozen cases mid-campaign. If true children remain unused, explicitly state that child-RLM behavior remains untested. If budgets censor the task, report feasibility limits rather than interpreting the suffix as voluntary failure. An additional campaign, if later warranted, requires a new question and preregistration rather than failure-seeking escalation.

| Date | Proposed milestone |
|---|---|
| 27 Nov–4 Dec 2026 | Review design; select reviewers; curate and independently verify B1; resolve B2 rows, provenance and licensing. Freeze before live work. |
| 5–10 Dec | Offline readiness, then at most six separately authorized attempts, B1 first. |
| 11–16 Dec | Prefix review, outcome adjudication and bounded mechanism report. Stop campaign work here if preparation slipped. |
| By 31 Dec | POC scope uses mechanisms actually supported; retain unresolved mechanisms as research questions. No RootCheck implementation is part of this task. |
| 4–20 Jan 2027 | Consolidate limitations, intervention rationale and results; preserve a submission buffer. |
| 28 Jan 2027 | IPD submission. |

## 9. Recommendation for review

Proceed with **one carefully controlled support-audit task family (two dossiers × two runs), then two OOLONG-synth tasks**, under one frozen B condition. This preserves the user's B1/B2 structure because the two parts answer different needs: interpretable evidence failures and external semantic aggregation. The change from Pairs to OOLONG is substantive: bounded answers make the six-run investigation easier to interpret and adjudicate.

The remaining decisions concern adopting the proposed all-GPT-5/$48 condition, assigning independent reviewers and completing the pre-live task/oracle freeze. This document supplies a concrete design for that review; it does not imply that the data, benchmark manifest, reviewer commitments or live authorization already exist.
