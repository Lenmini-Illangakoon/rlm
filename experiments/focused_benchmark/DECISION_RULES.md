<!-- @format -->

# Decision rules — selecting the RootCheck core contribution

**Status:** approved (v0.9 signed off 16 Dec 2026).
**Version:** 0.9.
**Target contribution-selection date:** 23 December 2026 (revised from 16 December 2026 in v0.9).
**Owner:** Lenmini Illangakoon.

Once approved, commit this file before tagging `focused-benchmark-pilot-v1`. The tag then shows that these rules existed before any focused benchmark result.

## 1. Purpose

- These rules guide how the main technical contribution is selected from the focused benchmark evidence.
- They support scientific judgement; they do not replace it.
- Because they are fixed before results exist, they reduce the risk of selecting evidence merely to justify an earlier RootCheck idea.

**Target:** select a defensible technical contribution by 23 December 2026 (v0.9; was 16 December 2026).

- Prioritise focused experimentation and avoid unnecessary investigation.
- If the evidence remains insufficient, carry out a targeted reassessment (Section 6) and document any necessary adjustment to the timeline.

## 2. How execution-strategy failures are identified

- A **candidate** is a decision, or a pattern of decisions, by the root model that was wrong or weak, as seen in the run records.
  - Examples: a poor plan, a missed check, a valid helper result misused, stopping too early, or not changing course after feedback.
- Each candidate is described in plain words, with links to the exact records where it appears.
- Each appearance is labelled **confirmed**, **suspected** or **indeterminate** (cannot be told from the records).

**What is not itself a candidate:**

- **Model limitation:** the model lacked knowledge and no better decision was available.
- **Infrastructure restriction:** host limits, time-outs, blocked access or censoring.
- **Helper-only errors**, unless the root's handling of them was also weak.

**Censored runs:**

- The host interruption itself is not a strategy fault.
- Root decisions that can be observed before the interruption may still count as evidence.
- Such evidence is marked as coming from a censored run.

## 3. How evidence is assessed

- **Selection requires fresh evidence:** a candidate may be selected only on focused benchmark evidence (Stages 1–3, or approved additional investigations under Section 6).
- **Historical evidence:** earlier phases, Campaigns A/B and the H2 mini-POC may inform and corroborate candidates, but cannot justify selection on their own.
- **H1–H6 labels:** these may be used as names, but the investigation is not shaped around them. New patterns are welcome.
- **Counting:** count independent origins. An error that spreads into later steps counts once.
- **Scoring:** use the independent evaluators. Keep resource-censored and infrastructure-blocked outcomes separate from natural failures.
- **Gold answers:** may be used for scoring and for failure analysis after the run. They are never shown to the runtime.
- **Causality:**
  - A wrong answer alone does not prove that a decision caused it.
  - Records can suggest a cause.
  - Only a controlled intervention can show improvement.

## 4. Contribution-selection criteria

Score every candidate on each check: **2 = yes, 1 = partly, 0 = no**. The maximum total is 14.

| #   | Check                         | 2 (yes)                                                                                                                                                        | 1 (partly)                                  | 0 (no)                                        |
| --- | ----------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------- | --------------------------------------------- |
| C1  | **Recurrence**                | Confirmed in 2 or more distinct tasks                                                                                                                          | Confirmed in 1 task, or suspected elsewhere | Single unclear case                           |
| C2  | **Impact**                    | Clear observable consequence: changed the score, or a large waste of time or cost                                                                              | Smaller but visible consequence             | No visible consequence                        |
| C3  | **Runtime detectability**     | Credible signal visible during the run, without gold answers                                                                                                   | Weak or partial signal                      | Only after the run, or only with gold answers |
| C4  | **Correctability**            | Plausible intervention during the run, without solving the task again                                                                                          | Possible but costly or uncertain            | No practical intervention                     |
| C5  | **Value beyond simple fixes** | Strong justification that the problem needs more than a better prompt, a schema check, a limit change or the RLM authors' hints                                | Some justification                          | A simple fix clearly suffices                 |
| C6  | **Novelty of the mechanism**  | The proposed mechanism is clearly different from related work (e.g. AdaPlanner, SERA, VeriHarness, ECT, EGRI, TRACE-RLM), even if the problem has been studied | Partly different                            | Mechanism already exists                      |
| C7  | **Feasibility**               | Core can be built and tested by the IPD deadline of 28 January 2027, subject to feasibility                                                                              | Possible with a reduced scope               | Not feasible in the timeline                  |

- C4, C5 and C6 are **preliminary assessments** at selection time.
- They are validated through evaluation (Section 8).

## 5. How the contribution is selected

1. **Eligibility (minimum requirements):**
   - C1 must score **2**.
   - Every other check must score **at least 1**.
   - A high total cannot make up for a missing basic requirement.
2. **Ranking:** rank the eligible candidates by total score.
3. **If totals are close or tied**, the higher C2, then C1, then C7, is a guide, not an automatic rule.
4. **Final selection** uses scientific judgement, informed by the ranking.
   - If the top-ranked candidate is not chosen, the reason must be written down.
5. **Record:** the choice, the scores, the runner-up and the justification, in the tracker's Decision tab and in the journey document.

## 6. If the evidence is insufficient

If no candidate is eligible, or the evidence cannot support a defensible choice:

- Carry out a documented reassessment of the existing evidence.
- Consult the supervisor.
- Additional investigations may be conducted when the existing evidence is insufficient to establish a defensible contribution.
  - Their purpose, scope, cost and any methodological changes must be documented and approved before execution.
  - Additional experiments must not be selectively designed merely to confirm a preferred candidate.
- Document any resulting change to the timeline.

## 7. Run stages

The pilot runs are the first source of real benchmark evidence, but not the only one.

| Stage                               | Runs          | Main purpose                                                                               |
| ----------------------------------- | ------------- | ------------------------------------------------------------------------------------------ |
| Stage 1 — Pilot                     | 6             | Verify experimental readiness and identify initial failure patterns.                       |
| Stage 2 — Main investigation        | 18 cumulative | Investigate recurring failures across distinct tasks and identify contribution candidates. |
| Stage 3 — Conditional investigation | 30 cumulative | Resolve remaining uncertainties if necessary.                                              |

**Pilot runs are research evidence, not only infrastructure tests.** Each pilot trajectory is examined for:

- the execution strategies the root generates, and how they evolve
- unsuitable decisions and their consequences
- whether runtime evidence could have revealed these problems
- whether RootCheck could meaningfully address them

Pilot evidence counts alongside later stages provided the experimental configuration remains comparable. If the pilot review requires a configuration change, pilot evidence is kept but reported separately.

**Stage 3** is allowed when needed to resolve:

- a tie
- material uncertainty about recurrence, impact or runtime detectability

Its purpose and cost must be documented and funded first.

Tasks are never replaced, skipped or reordered because of results. Every outcome is kept: successful, failed, censored and blocked.

**RLM-only scope (v0.9):**

- From Stage 2, only native RLM runs are made. The plain positions 7, 9, 11, 13, 15 and 17 are context only and are never run (`not_run_positions` in `config.json`).
- Reason: the research objective, which is to observe native RLM execution weaknesses and develop a RootCheck contribution. It is not a reaction to observed results.
- The fixed task order, the 30-position numbering, and every task are unchanged. No task is replaced or reordered.
- The pilot plain runs R01-A3, R03-A2 and R05 are kept as context.
- Stage 2 starts with R08, R10 and R12. R14, R16 and R18 are run only for research questions still open after the owner review that follows run 12, and only if funded.
- Owner review checkpoints: after runs 1, 2, 4, 8, 10 and 12.

## 8. Evaluation of the selected contribution

- Compare **native RLM** (baseline), the **simplest relevant fix** (comparator) and **RootCheck** (proposed mechanism) under the same conditions.
- Where feasible, include **unseen tasks**, not only the tasks used to discover the failure and design RootCheck. This reduces the risk of overfitting the contribution to the discovery examples.
- Evaluation confirms or revises the preliminary C4–C6 assessments.

## 9. Experimental integrity

- Preserve native RLM behaviour in baseline runs.
- Use approved configurations and fixed task selections.
- Keep host resource limits separate from natural execution failures.
- Verify that any added instrumentation (extra logging or checks) does not change native behaviour.
- Never expose gold answers to the runtime.
- **Provider-error recovery (v0.7):** the host may retry ONE eligible transient provider error per logical request, at most 3 per run, after a fixed 10 s delay, only if the time left covers the failed attempt's elapsed time plus the delay, and only under the same financial, resource, request-count and deadline limits as any request. Eligibility is the exact conjunction in the README (observed once: OpenAI via OpenRouter). Both physical attempts are kept in the trace and evidence; spend is the reported cost; a provider-triggered stop is never reported as a model or strategy failure.
- **Windows UTF-8 worker mode (v0.8):** the isolated worker starts with `-X utf8` (together with `-I -B`) so the native `LocalREPL` writes and reads text files as UTF-8, not the Windows code page. It changes no task, prompt, model, cap, deadline or native `rlm/` or `vendor/` file. A separate offline `selftest` command loads each frozen task context through the staged worker with no key, network or spend; it proves context loading only.
- **RLM output cap (v0.9):** every RLM request (root and sub-call, all domains) is sent with a 65,536-token output cap, instead of 32,768. Plain runs keep 125,000; they are not run in Stage 2.
  - 32,768 was a harness setting with no written rationale. Native RLM sends no cap.
  - The RLM paper (v3, §3.2) used GPT-5 at medium reasoning with GPT-5-mini sub-calls, and states no output cap for its main experiments. Its Appendix B (p. 17) acknowledges reasoning models exhausting their output allowance. The 4,096 cap in the paper belongs to a separate training experiment. (Owner-verified, 16 Dec 2026.)
  - Repository defaults and current provider limits are not yet verified.
  - **Bias disclosure:** decided after R04-A2 ended on the 32,768 cap, so it is not independent of results.
  - **Comparability:** the pilot RLM runs used 32,768 and are reported separately. A pattern seen in both is recorded as "seen under two cap settings".
  - **Fixed in advance, candidate 6.3 (results held only in reasoning):** if R10 still shows reasoning-heavy turns, the pattern has been observed under two different cap settings and across distinct tasks. If R10 finishes cleanly, the earlier pattern was not reproduced. That does not show the original cap caused it, because R10 and R04 are different tasks. Isolating the cap would need same-task runs at both caps, which is out of scope.
- **`length` replies (v0.9):** a `length` reply with null content still ends the run under any cap, because native RLM does not handle null content. It is read manually as resource censoring, as before. The recorded status stays `rlm_operational_failure`.
- **Reasoning effort (v0.9):** unchanged. Pairs uses medium; Mathematics and CS use high. This is recorded as a known difference from the paper, which used medium.

## 10. Amendments

- Justified amendments may be made at any time.
- Each amendment is versioned, dated, explained in the change log and committed.
- It must record whether focused benchmark results had already been observed, and why the change does not favour a particular candidate.

## Sign-off

| Name                       | Date        | Signature/initials  |
| -------------------------- | ----------- | ------------------- |
| Lenmini Illangakoon (v0.2) | 11 Dec 2026 | Lenmini Illangakoon |
| Lenmini Illangakoon (v0.3) | 11 Dec 2026 | Lenmini Illangakoon |
| Lenmini Illangakoon (v0.4) | 11 Dec 2026 | Lenmini Illangakoon |
| Lenmini Illangakoon (v0.5) | 12 Dec 2026 | Lenmini Illangakoon |
| Lenmini Illangakoon (v0.6) | 12 Dec 2026 | Lenmini Illangakoon |
| Lenmini Illangakoon (v0.7) | 13 Dec 2026 | Lenmini Illangakoon |
| Lenmini Illangakoon (v0.8) | 14 Dec 2026 | Lenmini Illangakoon |
| Lenmini Illangakoon (v0.9) | 16 Dec 2026 | Lenmini Illangakoon |

## Change log

| Version | Date        | Results observed? | Change                                                                                                                                                                                                                                                                                                                        | Reason                       |
| ------- | ----------- | ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------- |
| 0.1     | 11 Dec 2026 | No                | First draft                                                                                                                                                                                                                                                                                                                   | —                            |
| 0.2     | 11 Dec 2026 | No                | Added eligibility minimums; added a reassessment path and approved additional investigations; refined C5 and C6; allowed historical evidence to corroborate; allowed gold answers for analysis after the run; partial evidence from censored runs; broadened Stage 3; added an unseen-task evaluation principle; target dates | Owner review before any run  |
| 0.3     | 11 Dec 2026 | No                | Section 7: added stage purposes table; stated that pilot trajectories are research evidence and listed what each pilot is examined for; clarified when pilot evidence counts alongside later stages                                                                                                                           | Owner request before any run |
| 0.4     | 11 Dec 2026 | No                | Pairs root and helper models (GPT-5, GPT-5-mini, snapshot 2025-08-07) served by Azure via OpenRouter instead of OpenAI, which withdrew them from its API; GPT-5.2 unchanged (OpenAI). No other change to models, prompts, limits or tasks. Provider content-filter events are recorded and reported separately from strategy faults: a refused prompt (HTTP 400 content_filter) is infrastructure_blocked / content_filtered and is not retried; a filtered completion (finish_reason content_filter) keeps the run and is flagged in result.json and summary.md. | Provider availability; no benchmark result observed |
| 0.5     | 12 Dec 2026 | Yes: R01-A3 (plain, F1 0) and R02 (RLM, censored before any score) | Host accounting, dispatch and mailbox reading only; no change to models, providers, prompts, tasks, deadlines or run caps. (1) A provider reply with contradictory token details is recorded as a usage metadata anomaly and reconciled at its reported cost only when that cost is verified at the configured rates on the documented basis (reasoning within completion, cached input at its cached rate); otherwise the reservation is held and the campaign stops. A cost that does not match the rates on a reply with consistent token details is a host-only warning, while the reported cost is valid and within its reservation. Financial and resource limits (run and campaign caps, token limit, deadlines, memory) remain enforceable. (2) The per-run request limit is 1,200 for RLM runs only; plain runs keep 64. (3) Batched helper calls are dispatched up to 8 at a time (`provider_concurrency` 8), below the native batch limit of 16; this is recorded as an experimental limitation. A request that does not fit beside those in flight waits; the run stops only if it would not fit with nothing in flight. (4) A run stopped by a registered harness fault may be retried once with explicit authorisation; the earlier attempt is kept as partial evidence. (5) The worker re-reads a briefly unreadable reply file for up to 10 s and never past the run deadline; no provider request is resent. | R02 was stopped by a harness accounting check on a reply whose cost was fully explained, and its native helper strategy could not finish under sequential dispatch and a 64-request limit. The changes aim to reduce harness interference with native behaviour. Bias is not excluded: the higher request limit and concurrent dispatch apply to RLM runs only and may favour strategies that use many helper calls, and R01-A3 (plain) ran under v1.2. |
| 0.6     | 12 Dec 2026 | Yes: R01 to R03 (R01-A3 plain, F1 0; R02-A2 RLM, scored; R03-A1 plain, infrastructure_failed before any answer) | Host request deadline and failure classification only; three separate items. (a) **Classification defect (HF-02, confirmed):** a host time-out that ended a TLS request during a chunked reply surfaced as `IncompleteRead` and was recorded as infrastructure_failed instead of resource_censored / request_timeout. Once a host bound has fired, any socket or HTTP error is now recorded as request_timeout (stop class deadline) with the original exception class kept; without a host bound it stays infrastructure_failed. (b) **Resource-policy amendment:** the 600 s per-request limit is removed; every plain, RLM root and RLM sub-call request may run until the run's absolute deadline (Pairs 1,800 s; Mathematics and CS 3,600 s, unchanged). A 600 s advisory is recorded for each request and never enforced. (c) **Retry authorisation:** the owner authorises ONE retry of R03 at v1.4 because (1) a classification defect is confirmed and (2) v1.4 removes the per-request limit that is strongly supported as having ended the request. The retry runs before run 4. No change to models, providers, prompts, tasks, sampling, token limits, run caps, request limits, deadlines or native RLM behaviour. Earlier results stay under their original configuration. | The 600 s per-request limit is strongly supported as having ended R03-A1 (not confirmed: v1.3 did not record when its timer fired). The change aims to remove a host limit that ended a request the model was still working on. Made after results were observed. Bias is not excluded: removing the limit may help plain runs more than RLM runs. No answers, scores or observed strategies were used to change tasks, prompts, models or sampling. |
| 0.7 | 13 Dec 2026 | Yes: R01 to R04-A1 (R04-A1 RLM, ended rlm_operational_failure after 12 iterations, unscored) | Host provider-error recovery only; three separate items. (a) **Response-handling gap (confirmed):** R04-A1 request-00031 returned HTTP 200 with finish_reason error, error code 502 (provider_unavailable) and null content; the host delivered it as an ordinary reply and native RLM raised TypeError. The external trigger was the provider; the missing handling is in the harness and in native RLM. (b) **Policy amendment:** the host retries ONE eligible provider error per logical request (at most 3 per run, plain, root, helper, batched and recursive requests together) after a fixed 10 s delay that counts against the run deadline, only if the time left is at least the failed attempt's elapsed time plus 10 s (checked again before admission), and only if the retry passes fresh admission under every existing limit. Eligibility is a conservative conjunction (HTTP 200, a verified provider, finish_reason error, a structured transient error, null or empty content, no refusal or content filter; a transient label never overrides an auth, payment, rate or client-error status). Output-token exhaustion, refusals, content filtering, wrong answers, empty successful replies, partial-content errors and unrecognised shapes are not retried. Verified path: OpenAI via OpenRouter only (observed once); Azure (Pairs) has no observed shape and is not covered. Spend is the reported usage.cost; upstream_inference_cost is diagnostic only. A second eligible failure, an exhausted allowance, too little time or a denied admission stops the run with a stated provider or resource reason, never as a model or strategy failure. Both physical attempts are kept. (c) **Retry authorisation (HF-03): AUTHORISED by the owner, 13 Dec 2026.** Exactly ONE fresh retry of R04-A1 (R04-A2, attempt 2, not a continuation) is authorised. This makes it eligible only and does not start it; every identity, evidence, attempt, financial, review and run-order gate still applies, and the operator runs it. It was authorised before the v1.5 tag so that the tagged commit contains it. R04-A1's classification and unscored outcome are unchanged. No change to models, providers, prompts, tasks, sampling, token limits, run caps, request limits, deadlines or native RLM behaviour. Earlier pilot results stay under their original protocols. | R04-A1 ended on a transient provider error that the harness passed to native parsing. Made after results were observed, so it is not independent of R04-A1. Bias is not excluded: consistent recovery does not necessarily remove differential benefit, because a plain run has one request exposed to a transient error and a multi-request RLM run has many. No answer, score or observed strategy was used to change tasks, prompts, models or sampling. Owner sign-off: 13 Dec 2026. |
| 0.8 | 13 Dec 2026 | Yes: R01 to R06-A1 (R06-A1 RLM, ended rlm_operational_failure after zero provider dispatches, unscored) | Host worker launch and an offline check only; three separate items. (a) **Windows encoding failure (confirmed; not registered as a harness fault, since the zero-dispatch retry route applies):** R06-A1 (cs HM_easy_50, RLM) stopped 3.4 s into the worker, before any provider request (0 requests, 0 tokens, $0, no ledger ticket). Native `LocalREPL.add_context` (`rlm/environments/local_repl.py` lines 439-440) writes a string context with `open(path, "w")`, which uses the Windows default code page (cp1252) in the isolated worker; the task text contains characters cp1252 cannot encode (first at index 1676, reported as 1710 after Windows newline translation), so it raised UnicodeEncodeError. The host builds the worker environment from literals and starts it with `-I`, which ignores `PYTHONUTF8`, so the operator's console is not involved. (b) **Fix (host only):** `-X utf8` is added to the worker command in `isolation.py` (now `-I -B -X utf8`); the restricted environment block, AppContainer, job limits and `rlm/` and `vendor/` are unchanged. It affects Windows only (the launcher is Windows-only). Text that already encoded in cp1252 loads as the identical string; only the bytes on disk of non-ASCII text can differ, and text that previously crashed now loads. (c) **Offline self-test:** a separate `selftest` command (not part of preflight, which still writes nothing) builds the real stage, launches the staged worker with the live flags and loads each of the 15 frozen task contexts through the native `LocalREPL`, checking length and SHA-256; no key, network, provider call or spend; gold is not read. It proves context loading only. **Why preflight did not detect it:** preflight checks admission, identity, ledger, routing, key and funding only; it never starts the worker or opens a task context, and the offline tests used ASCII fixtures. **Affected inputs:** 6 of 15 task inputs (all 5 CS HM tasks and Math conditional_easy_6); 6 of 15 RLM runs, positions 6, 10, 12, 18, 24 and 30, of which 5 remain; plain runs, Pairs and the other 4 Math tasks are unaffected. **Verified offline:** before the fix the self-test fails for exactly those 6 inputs with the R06-A1 error and passes for the other 9; after it all 15 load with identical length and SHA-256, and for the 9 earlier inputs the loaded context and the bytes on disk are identical; the evaluator returns the recorded verdicts on the saved R02-A2, R03-A2 and R05 outputs, with and without non-ASCII text added. R06-A1 stays a separate, unscored operational failure. **Retry authorisation:** the owner authorised ONE fresh retry of R06-A1 on 14 Dec 2026 (R06-A2, attempt 2, not a continuation) through the existing `--retry-zero-dispatch` route (no ledger ticket); every identity, evidence, attempt, financial, review and run-order gate still applies, the operator runs it, and Stage 2 is not authorised. No change to models, providers, prompts, tasks, sampling, token limits, run caps, request limits, deadlines, routing or native RLM behaviour. Earlier results, tags, evidence packs and ledger records are preserved under their original protocols. Proposed stage tag `focused-benchmark-pilot-v1.6` (not yet created); proposed `config.json` SHA-256 `dc0425322112542152bf1e77d00389583f2f4c26ed3102a58af28364855d2537` (v1.5: `d42342c9...876c`). | R06-A1 ended on a harness fault that no earlier run exercised, because earlier RLM inputs were ASCII. Made after results were observed (R01 to R06-A1), so it is not independent of them. It changes no condition: both plain and RLM runs keep the same prompts, models and limits, and the change affects only RLM runs whose context could not previously load. Bias is not excluded: it lets 5 remaining RLM runs start that would otherwise stop, and a retry of R06 follows an unscored attempt. No answer, score or observed strategy was used to change tasks, prompts, models or sampling. Owner sign-off: 14 Dec 2026. |
| 0.9 | 16 Dec 2026 | Yes: Stage 1 closed, R01 to R06-A2 (final pilot review, 16 Dec 2026) | Protocol scope, RLM output cap, stage gate, selection date and host ledger persistence; six separate items. (a) **RLM-only scope:** plain positions 7, 9, 11, 13, 15 and 17 are context only and never run (`not_run_positions`). The 30-position numbering, the fixed task order and every task are unchanged. `live.py` refuses a listed position, and the "earlier runs attempted" check skips listed positions. The rule that a later run blocks the retry of an earlier one is unchanged. R01-A3, R03-A2 and R05 are kept as context. (b) **RLM output cap 32,768 to 65,536** for every RLM request (root and sub-call, all domains). `proposed_limits.output_tokens` is the single source: the worker reads it from the configuration the host sends, the host refuses any other value, and the routing check still requires each endpoint's maximum to be at least the cap (saved records: GPT-5 128,000, GPT-5-mini 360,000, GPT-5.2 128,000). The ledger's 128,000 hard limit is unchanged, and plain runs keep 125,000. Facts, comparability, the fixed reading for candidate 6.3, and the `length` reading are in §9. (c) **Stage gate and reviews:** `approved_max_stage` 1 to 2; `review_after_runs` 1, 2, 4, 8, 10 and 12. `approved_spending_usd` stays $18. The worst case for R08, R10 and R12 at their run caps is $11 ($2 + $4.50 + $4.50), so exposure would reach about $15.77 of $18 (exposure at the close of Stage 1: $4.76902370). R14, R16 and R18 are held back by the owner review after run 12 and by spending. (d) **Reasoning effort unchanged** (Pairs medium; Mathematics and CS high), recorded as a known difference from the paper (medium). (e) **Contribution-selection target** moved from 16 to 23 December 2026. C7's milestone moves from 27 December 2026 to the IPD deadline, 28 January 2027. The feasibility requirement itself is unchanged, and no other intermediate deadline is introduced. (f) **Host ledger persistence:** a campaign ledger save that Windows refuses with PermissionError (seen once under concurrent dispatch in the offline suite, never in a live run) is retried up to 5 times, 1.55 s in all. Only the write and replace of the state already in memory is retried, under the ledger lock throughout. No reconciliation, reservation or settlement step runs again. Each retry is recorded in the run's console and, for RLM runs, in `host.jsonl` (`ledger_save_retried`). If the last attempt fails, the temporary file is removed and the error stops the run as before (fail closed). No change to tasks, prompts, models, reasoning effort, run caps ($2 Pairs; $4.50 Mathematics and CS), deadlines, request limits, seed, routing or native `rlm/` and `vendor/` files. Earlier results, tags, evidence packs and ledger records are preserved under their original protocols. Proposed stage tag `focused-benchmark-pilot-v1.7` (not yet created); proposed `config.json` SHA-256 `70906ae0978b3e4abdf8cef0346ad70261de9f29495a54f8e11761f5eebf3ead` (v1.6: `dc042532...2537`). | (a) Owner decision of 16 Dec 2026 on the research objective (native RLM execution weaknesses and a RootCheck contribution), not observed results. Dropping plain positions is a scope decision under §7. (b) R04-A2 ended on the 32,768 cap. That cap had no written rationale, and native RLM sends none. Made after results were observed (R01 to R06-A2), so it is not independent of them: the cap change follows R04-A2's resource stop. Bias is not excluded: a larger cap may favour long reasoning turns, and it brings run-budget denial and deadline stops closer. Pilot RLM evidence (32,768) is reported separately. No answer or score was used to change tasks, prompts or models. Owner sign-off: 16 Dec 2026. |
