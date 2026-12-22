# Focused benchmark implementation and offline verification

Status: Stage 1 approved by the owner on 2026-12-11: up to $18 of actual spending and a campaign ledger ceiling of $18. `config.json` now has `live_enabled: true`, `approved_spending_usd: "18"` and `approved_max_stage: 1`. Live runs start only through `live.py`, from the clean commit tagged with `stage_tag`, now `focused-benchmark-pilot-v1.5` (approved by the owner on 13 December 2026 in `DECISION_RULES.md` v0.7). Apart from the provider amendment (v1.2), the host accounting and dispatch amendment (v1.3), the request deadline amendment (v1.4) and the provider-error recovery amendment (v1.5) below, the technical configuration and per-run ceilings approved on 2026-12-10 are unchanged.

Run 1 (Pairs `7`, plain) has two attempts, neither with model work. Their records are kept as written; the corrections are recorded in the next attempt's own records, never by rewriting earlier ones.

- **Attempt 1** (`focused-benchmark-pilot-v1`): OpenRouter answered HTTP 401 ("User not found"), because the key was pasted wrongly. It was recorded as `resource_censored` / `missing_usage_or_cost`; the correct reading is `infrastructure_blocked` / `auth_rejected`.
- **Attempt 2** (`focused-benchmark-pilot-v1.1`): HTTP 404, "No allowed providers": OpenAI no longer serves GPT-5, and only Azure does. It was also recorded as `resource_censored` / `missing_usage_or_cost`; the correct reading is `infrastructure_blocked` / `provider_unavailable`.

## Protocol amendment v1.2 (11 December 2026)

- **Why.** OpenAI withdrew GPT-5 and GPT-5-mini from its API. OpenRouter now lists them only from Azure, so a request limited to OpenAI is refused (run 1, attempt 2).
- **What changed.** The Pairs root and helper models (`openai/gpt-5` and `openai/gpt-5-mini`, snapshot 2025-08-07) are served by Azure through OpenRouter. GPT-5.2 (Mathematics and CS) stays with OpenAI's standard endpoint. `config.json` now has a per-model allow-list (`provider_only`) and the expected served snapshots (`served_snapshots`). Fallbacks stay off and required-parameter enforcement stays on. Recorded as `DECISION_RULES.md` v0.4.
- **What did not change.** Models, snapshot names, prompts, tasks, sampling (seed, reasoning effort), token and request limits, deadlines, run caps and prices. Azure's prices equal those in `accounting.py`, so reservations are unchanged. A test proves every other configuration value is identical to v1.1.
- **Comparability.** The model snapshot is the same; the hosting is not. Azure puts its own content filter in front of the model, and its serving stack differs, so `seed` does not give identical outputs across providers. The risk is low for scores in general but not zero for individual trajectories. Pairs results are described as "GPT-5 (2025-08-07) served by Azure via OpenRouter". Every content-filter event is recorded and reported separately from strategy faults. No benchmark result had been observed before this change.
- **Deadline.** Microsoft retires Azure gpt-5 (2025-08-07) on 9 February 2027; requests then return `410 Gone`. All Pairs runs (positions 1, 2, 7, 8, 13, 14, 19, 20, 25, 26) must finish before then. Azure gpt-5-mini retires on 13 July 2027.
- **Checks added.** A free routing check before the key prompt, a read-only `preflight` command, a per-reply served-identity check, content-filter handling, and up to 3 attempts per run after refusals before any model work. See "Live runs".

## Protocol amendment v1.3 (12 December 2026)

- **Why.** Run 2 (Pairs `7`, RLM) was stopped by the host, not by the model or a limit. A GPT-5-mini helper reply (Azure) reported 104 reasoning tokens inside 58 completion tokens. v1.2 treated any such contradiction as unknown usage and stopped the campaign, although the reported cost ($0.0001345) matched 74 input and 58 output tokens at the configured rates exactly. Run 2's native strategy also needed about 807 helper calls: the 64-request limit would have stopped it at request 65, and one-at-a-time dispatch (about 2.6 s per helper call) could not finish within 1,800 s. Run 2 attempt 1 is kept, unchanged, as a censored attempt.
- **Usage metadata anomalies.** Every reply's cost is now checked against its reported tokens at the configured rates, including cached input, within $0.000000001 (below the cheapest single token, a cached GPT-5-mini input token at $0.00000003). The documented basis is the only accepted one: reasoning is part of `completion_tokens`. The check fails if any other usage component is non-zero (cache writes, audio, image, BYOK, an unknown field) or if `cost_details.upstream_inference_cost` disagrees with `cost`.
  - Contradictory token details (reasoning above completion, cached above prompt, or a malformed count) are recorded as a `usage_metadata_anomaly`, with the reported values and both readings: completion includes reasoning, and completion excludes it.
  - **Cost verified:** the reply is reconciled at the reported cost, its reservation is released, and the run continues. Prompt + completion + reasoning counts against the token limit (236 for the R02 reply, not 132). Reported values are never altered; the conservative count is stored separately as `tokens_counted`.
  - **Cost not verified**, including a cost that matches only completion + reasoning: the request-level reservation is held, the ticket is `usage_unknown` and the campaign stops (`inconsistent_usage_details`), as before. Both calculations are recorded.
  - On a reply with consistent token details, a cost that does not match the rates is a host-only warning (`cost_check_mismatch`), not a stop, while the reported cost is valid and within its reservation. Financial and resource limits (run and campaign caps, token limit, deadlines, memory) remain enforceable. All nine replies seen before v1.3 match exactly.
  - Cached-input rates are the `input_cache_read` prices of the approved endpoints in the saved listings `.local/review/v1.2-captures/endpoints-*.json` (captured 2026-12-11T15:08:51Z): GPT-5 (Azure) $0.125, GPT-5-mini (Azure) $0.03, GPT-5.2 (OpenAI) $0.175 per million tokens. A test checks `CACHED_RATES` against those files.
- **Request limit.** 1,200 requests for every RLM run (Pairs, Mathematics, CS); plain runs keep 64 (the limit applies to RLM runs only). Deadlines and run caps are unchanged and remain the binding safeguards; a domain-specific count limit would add another unequal interference.
- **Dispatch.** The host now sends up to `provider_concurrency` = 8 requests at once. Each request is still admitted one at a time against every reservation already outstanding: request limit, token reservation, run cap and campaign cap. A request that fits only once in-flight requests are reconciled **waits** (`admission_deferred`, host-only); the run stops only if the request would not fit with nothing in flight. Each request's timeout ends by the run deadline. On any stop, the host admits nothing more, waits for every in-flight request, reconciles it (or marks it unknown) and delivers none of them (`drained` events, and a `drained` list in `failure.json`). Replies are written to the outbox of the request they answer; the official `llm_query_batched` returns them in prompt order. With `provider_concurrency` = 1 the host behaves exactly as v1.2.
- **Experimental limitation.** The official RLM sends up to 16 batched helper calls at once (`LMHandler(batch_max_concurrent=16)`). In our worker, `asyncio.to_thread` caps this at the default thread pool, min(32, CPUs + 4): 12 on the 8-CPU host used here. The host then dispatches up to 8. Effective concurrency also falls when reservations do not fit: Pairs helpers (about $0.069 reserved each under a $2 cap) keep 8 until about $1.44 is spent; GPT-5.2 helpers in Mathematics and CS (about $0.49 each under $4.50) keep 8 until about $0.61 is spent, then 7, 5 at $2 spent and 3 at $3 spent; larger helper prompts lower these numbers. It changes how many helper calls overlap; prompts are unchanged and the official batch call still returns replies in prompt order (see "Aim and bias" below).
- **Mailbox read.** In one offline concurrent test (10 helper calls), the sandboxed worker could not read one reply file just after the host wrote it (Windows `Permission denied`; cause suspected to be a brief hold by another reader, not confirmed). The model saw that slot as a failed helper call. The worker now reads such a file again for up to 10 s, and never past the run deadline (the host sends it the time left at launch). It records `mailbox_read_retried` (with the number of re-reads) in its events and, if the file is still unreadable, `mailbox_read_failed` (ended by `retries` or `deadline`) and then fails loudly. Nothing is resent to the provider.
- **Records.** `failure.json`, `outcome.json` and `result.json` carry a `stop_class` (`cost_untrusted`, `budget_or_resource`, `deadline`, `identity`, `provider_refusal`, `safety`, `gate` or `infrastructure`); statuses are unchanged. The run's own stop reason is now saved to the campaign ledger (v1.2 left `runs[...].stop` unsaved). `result.json` lists `usage_anomalies`, `usage_anomaly_count`, `host_warnings`, the run's request limit and dispatch concurrency; `summary.md` shows them.
- **Harness-fault retry.** A run stopped by a registered, confirmed harness fault (`harness_faults` in `config.json`) may be retried once, with `--retry-harness-fault <ID>`, only at the tag that fixes the fault, with the ledger reconciled and the run cap funded. HF-01 is run 2 attempt 1's stop (HF-02, run 3 attempt 1's, was added in v1.4). The earlier attempt, its pack and its costs are never changed.
- **What did not change.** Models, providers, prompts, tasks, sampling, native RLM code, deadlines, run caps, campaign ceiling, token limits and memory limit. A test proves every other configuration value is identical to v1.2. Recorded as `DECISION_RULES.md` v0.5 (initialled 12 December 2026).
- **Aim and bias.** The changes aim to reduce harness interference with native RLM behaviour. Bias is not excluded: the higher request limit and concurrent dispatch apply to RLM runs only, and may favour strategies that use many helper calls. Concurrent dispatch also raises the chance of a provider rate-limit reply mid-run, which stops the run as before.
- **Comparability.** Run 1 attempt 3 (plain) ran under v1.2. A plain run sends one request: v1.3's concurrency and request-limit changes cannot affect it, and its one reply had consistent token details, so v1.3 would have reconciled it the same way. It stays valid evidence. RLM runs from v1.3 on can finish strategies that v1.2 would have censored; no RLM run completed under v1.2.

## Protocol amendment v1.4 (12 December 2026)

Three things are kept apart here, in `config.json` (`harness_faults.HF-02`) and in `DECISION_RULES.md` v0.6: (a) a confirmed classification defect, (b) a resource-policy amendment, and (c) the owner's authorisation of one retry.

- **Why.** Run 3 (Mathematics `dag_first_easy_2`, plain, GPT-5.2) attempt 1 ended `infrastructure_failed` with `IncompleteRead` after 608.7 s. OpenRouter recorded the generation as ended after 599.8 s with provider status 499 (client disconnected), finish reason "cancelled", and 1,654 input and 6,432 output tokens (all reasoning) billed at $0.0929425. The v1.3 per-request limit of 600 s is **strongly supported as having ended** the request; this is not confirmed, because v1.3 did not record when its timer fired. Run 3 attempt 1 is kept, unchanged.
- **(a) Classification defect (HF-02, confirmed).** When the host's own request timer ended a TLS request during a chunked reply, `http.client.IncompleteRead` (an `HTTPException`, not an `OSError`) escaped the time-out conversion, so a host time-out was recorded as `infrastructure_failed` instead of `resource_censored` / `request_timeout`. An offline loopback TLS reproduction confirmed this. Now, once a host bound has fired, any `OSError` or `HTTPException` is recorded as `request_timeout` (stop class `deadline`), and the original exception class is kept (`original_exception`). Without a host bound it stays `infrastructure_failed`; an operating-system time-out that carries an errno (such as WinError 10060) is recorded as `NetworkTimeout`, not as a host time-out. The decision is made once, so the record and the classification agree.
- **(b) Resource-policy amendment.** The 600 s per-request limit is removed. Every provider request (plain, RLM root and RLM sub-call) may run until the run's **absolute** deadline: Pairs 1,800 s, Mathematics and CS 3,600 s, unchanged. The time left is computed from that deadline when the request's timer starts, so key reading, authorisation, connection set-up, back-pressure waits, concurrent dispatch and the drain after a stop cannot extend it. The host bounds each request two ways, both set from the deadline: an abort timer that shuts the socket, and the socket's own time-out.
- **Advisory, diagnostic only.** `request_advisory_seconds` is 600 for every domain. It cuts nothing, changes nothing and adds no timer: after each request the host records the elapsed time and whether it exceeded 600 s (`advisory_exceeded`).
- **(c) Retry authorisation.** The owner authorises ONE retry of run 3 at v1.4 because (1) a classification defect is confirmed and (2) v1.4 removes the per-request limit that is strongly supported as having ended the request. It uses `--retry-harness-fault HF-02` and must run before run 4: once run 4 has started, run 3 is never repeated (the sequence rule is unchanged).
- **Request diagnostics.** For each request the host records only: its role (`plain`, `root` or `sub_call`, which covers helpers and recursive children), the time left to the run deadline, dispatch, header and failure times (UTC), whether the request was sent and headers received, the HTTP status, `host_timer_expired`, which host bound fired (`host_timer`), elapsed seconds, the advisory result and, on failure, the exception class with allow-listed numbers only (bytes received for `IncompleteRead`, errno for `OSError`). Exception text, response fragments, headers and URLs are never kept. RLM runs write these on `provider_response` and `request_failed` events in `host.jsonl`; plain runs write `request-diagnostics.json`, and `failure.json` carries the same `request` record. `result.json` lists them and `summary.md` shows the longest request and how many exceeded the advisory.
- **What `host_timer_expired: false` means.** Only that neither host bound fired. It does not show that OpenRouter or the provider ended the request: a gateway, network or local socket problem is equally possible. No record claims an upstream cause.
- **Plain run admission record.** `run-admission.json` for a plain run now gives the run's own limits under `limits` (Mathematics and CS: $2, 64 requests, 125,000 output tokens, 3,600 s); until v1.4 it gave the campaign ledger's maxima there. Those maxima are kept separately as `campaign_limits`.
- **What did not change.** Models, providers, prompts, tasks, sampling, token limits, run caps, campaign ceiling, request limits, deadlines, memory limit and native RLM behaviour. `vendor/` and `rlm/` are unchanged. A test proves every other configuration value is identical to v1.3. Recorded as `DECISION_RULES.md` v0.6.
- **Aim and bias.** The change was made after results were observed (runs 1 to 3). It aims to remove a host limit that ended a request the model was still working on. Bias is not excluded: removing the limit may help plain runs more than RLM runs, because a plain run's one request carries the whole task, while RLM requests have so far been shorter. No answer, score or observed strategy was used to change tasks, prompts, models or sampling.
- **Comparability.** No request in runs 1 and 2 came near 600 s (the longest took 165.3 s, run 2 attempt 2), so the limit never bound them, and their records stay valid under their original configuration. Run 3 attempt 1 stays a recorded attempt under v1.3.

## Protocol amendment v1.5 (13 December 2026)

Status: approved by the owner and signed off in `DECISION_RULES.md` v0.7 on 13 December 2026; verified offline (466 tests in one session); committed and tagged `focused-benchmark-pilot-v1.5`. Three things are kept apart, in `config.json` (`harness_faults.HF-03`) and in `DECISION_RULES.md` v0.7: (a) a confirmed response-handling gap, (b) a policy amendment, and (c) the owner's authorisation of ONE fresh retry of R04-A1 (R04-A2), which makes it eligible and executes nothing.

- **Why (confirmed).** R04-A1 (Mathematics `dag_first_easy_2`, RLM, GPT-5.2 via OpenAI) ended `rlm_operational_failure` after 12 completed iterations. Request `request-00031` returned HTTP 200 with `finish_reason` "error", an error object (code 502, `provider_unavailable`, "servers are currently overloaded") and `content` null, after 308.7 s. The host delivered it as an ordinary reply, the recording client returned `None`, and native RLM raised `TypeError` in `find_code_blocks`. The external trigger was the provider. The missing handling is in the harness and in native RLM, which handles neither a null reply nor a choice-level error. R04-A1's classification and its unscored outcome are unchanged and its pack is untouched.
- **(b) What v1.5 does.** It adds ONE host-side retry of an *eligible* provider error. The worker, the REPL and native RLM never see the failed reply, so no native code changes (`rlm/`, `vendor/`, `runtime.py`, `worker.py` and `observation.py` are unchanged).
- **Eligibility (all must hold).** HTTP 200; a provider listed in `provider_error_retry.verified_providers`; exactly one choice with `finish_reason` "error", `native_finish_reason` null, a structured `error` object and null or empty content; no refusal, tool call or content-filter indication; an integer error code in `transient_codes` (500, 502, 503, 504); an `error_type`, if given, in `transient_error_types` (`provider_unavailable`); and a top-level `error`, if given, with the same code. A transient label next to an auth, payment, rate-limit or other client-error status (401, 402, 403, 429, 4xx) is **not** eligible, and neither is metadata that is not an object. Excluded, keeping their existing behaviour: output-token exhaustion (`length`), refusals, content filtering, wrong answers, empty successful replies, partial-content errors and every unrecognised shape.
- **Verified provider paths.** OpenAI via OpenRouter: yes, observed once (R04-A1, 12 December 2026). Azure (Pairs): no error shape has been observed, so none is listed and Azure replies keep their existing behaviour. No other format is claimed. Adding a provider needs an observed reply and an owner decision.
- **Delay.** A fixed 10 s (`delay_seconds`), recorded in the trace. It counts against the run's absolute deadline. In RLM runs the host keeps accounting, settling and delivering other requests while a retry waits; in a plain run the delay is the only thing the run is doing.
- **Limits.** At most 1 retry per logical request (`max_per_request`) and 3 per run (`max_per_run`), plain, root, helper, batched and recursive child requests together. A scheduled or queued retry counts at once, so concurrent failures cannot exceed the allowance.
- **Minimum time.** A retry is scheduled only if the time left to the run deadline is at least the failed attempt's host-observed elapsed time plus 10 s. It is checked again after the delay, immediately before admission. The deadline is never extended.
- **Fresh admission.** Every retry takes a new ledger ticket and must pass the run budget, campaign budget, token limit, request-count limit, input capacity, the absolute deadline and the provider restrictions. A retry that fits only once other requests settle waits (`admission_deferred`); one that cannot fit stops the run with its existing classification. No limit is raised.
- **State preserved.** Same body, model, seed, provider and sampling; no fallback. The logical request ID, the worker's wait, the REPL state and the native history are kept. Each physical attempt has its own ticket, linked by `retry_of` (ledger row, `dispatch` event and trace) and `retry_attempt`. Only the final successful reply is delivered, exactly once.
- **Accounting.** Spend is the reply's reported `usage.cost`. `upstream_inference_cost` is recorded as `upstream_inference_cost` on the ticket, as a diagnostic only. R04's reply reported cost 0 with an upstream cost of $0.04368525: that known pattern on an eligible error is labelled `expected: eligible_provider_error_zero_charge` on its host warning, only when it is the sole discrepancy; any other discrepancy keeps its unlabelled warning, and the larger figure is never used as spend. Every reported token counts, failed attempts included. A reply with a missing, invalid or unreliable cost keeps the existing conservative stop and is never retried. Nothing about historical `request-00031` is modified or reconciled. Whether OpenRouter charged for it is **indeterminate** until the owner checks the dashboard.
- **Termination.** An eligible reply is never delivered to native parsing. The run stops, and says why, as follows:

| Reason | When | Status | Stop class |
|---|---|---|---|
| `provider_error_after_retry` | the retry also ended in an eligible error | `infrastructure_failed` | `provider_error` |
| `provider_retry_allowance_exhausted` | a fourth eligible failure in the run | `infrastructure_failed` | `provider_error` |
| `provider_retry_insufficient_time` | too little time, before or after the delay | `resource_censored` | `deadline` |
| `wall_clock` | the deadline passed while a retry waited | `resource_censored` | `deadline` |
| `run_budget`, `request_limit` and the other admission limits | the retry's own admission was denied | `resource_censored` | `budget_or_resource` |

A provider-triggered stop is never described as a model or strategy failure. On any stop the host admits nothing more and settles every in-flight ticket once (`drained`); a retry still waiting is recorded as `provider_retry_abandoned`; nothing is delivered.
- **Records.** New events in `host.jsonl` appear only when a retry is involved: `provider_error_retry_scheduled`, `provider_retry_refused`, `provider_retry_abandoned` and `provider_error_unretried`; the retry's `dispatch` event and trace gain `retry_of` and `retry_attempt`, and a failed attempt's trace gains `provider_error` and `retry_scheduled`. A plain run keeps `response-attempt-N.json` and `request-diagnostics-attempt-N.json` for each superseded attempt; `response.json` is always the final reply. `result.json` gains `requests.provider_error_retries` (eligible errors, retries, `retry_pairs`, the allowance and the delay) and `summary.md` gains a "Provider-error retries" row, which is always present. First-attempt successes write the same records as v1.4, apart from this row and field and variable timestamps.
- **Native usage summary.** The native worker's own usage summary may leave out a hidden failed attempt, because the worker never sees it. The host ledger and `host.jsonl` are the record of every physical request and every token.
- **Configuration.** `provider_error_retry` in `config.json`: `delay_seconds` 10, `max_per_request` 1, `max_per_run` 3, `verified_providers`, `transient_codes`, `transient_error_types`. `stage_tag` is `focused-benchmark-pilot-v1.5`.
- **HF-03.** Registers the exact R04-A1 execution (run ID, attempt 1) with `retry_authorised: true` (owner authorisation, 13 December 2026, recorded in `DECISION_RULES.md` v0.7). The authorisation covers exactly one fresh run (R04-A2, attempt 2), not a continuation, and does not start it: the operator runs it. It was set before tagging because `retry_authorised` is part of the tagged commit and a later change would leave HEAD off the clean tag. `--retry-harness-fault HF-03` checks the run ID, attempt and tag and also reads the run folder: the recorded `rlm_operational_failure` status, the worker's `TypeError` traceback, and a final reply in `host.jsonl` that satisfies the same eligibility predicate. It does not rely on the generic status alone, because R04 has no `failure.json`. HF-01 and HF-02 are unchanged.
- **Remaining limits.** Eligibility rests on one observed reply. A plain run's retry needs the plain run's request-count limit to allow a second request (64 in a live run). Batched and recursive child requests use the same mailbox path as helpers and are covered by the same code; the offline tests exercise root, helper and batched requests through the host and one root request through the real worker.
- **Aim and bias.** The amendment was introduced after R04-A1 was observed, so it is not independent of that result. It aims to remove a host-visible provider failure that ended a run the model was still working on. Consistent recovery does not necessarily remove differential benefit: a plain run has one request and so one exposure to a transient error, while a multi-request RLM run has many, so the same policy may help the two conditions unequally. No answer, score or observed strategy was used.
- **Comparability.** Earlier pilot results (runs 1 to 3 and R04-A1) stay under their original protocols and configurations. Results from v1.5 on are reported under v1.5.

## Protocol amendment v1.6 (14 December 2026)

Status: approved by the owner and signed off in `DECISION_RULES.md` v0.8 on 14 December 2026; verified offline (473 tests); committed and tagged `focused-benchmark-pilot-v1.6`. It changes the host only. Nothing under `rlm/` or `vendor/` is modified.

- **Why (confirmed).** R06-A1 (CS `HM_easy_50`, RLM) ended `rlm_operational_failure` with zero provider requests. Native `LocalREPL.add_context` writes a string context with `open(path, "w")` and no encoding, which on Windows is the code page (cp1252). The task text contains characters cp1252 cannot encode, so the worker raised `UnicodeEncodeError` before any model call. Six of the 15 task inputs are affected (all five CS tasks and Math `conditional_easy_6`), so six RLM runs: positions 6, 10, 12, 18, 24 and 30. Plain runs and Pairs are not.
- **The fix.** `isolation.py` starts the worker as `-I -B -X utf8`. `-I` ignores `PYTHONUTF8`, so the flag must be on the command line. The restricted environment, AppContainer and job limits are unchanged. Windows only, since the launcher is Windows-only. Text that already encoded in cp1252 loads as the identical string.
- **`selftest` (offline, separate from preflight).** `live.py selftest [TASK_ID ...] [--report PATH]` builds a real stage, launches the staged worker with the live flags and loads each frozen task context through the native `LocalREPL`, comparing length and SHA-256. It needs no key, no network and no provider call, costs nothing, and never reads gold or touches the ledger, runs or evidence. It registers a temporary sandbox profile and a stage folder under `.local/staging`, and removes both when it ends, also on failure. With no argument it checks all 15 tasks; the exit code is non-zero if any fails.
- **Workflow.** Run `selftest`, then `preflight`, then `run`. Preflight is unchanged: it checks admission only and still writes nothing.
- **Scope.** The self-test proves context loading on this machine only. It does not prove that model-written code, a helper call, a full run or the evaluator on a different machine is free of encoding limits.
- **Bias and comparability.** The amendment was made after R01 to R06-A1 were observed. It lets five remaining RLM runs start that would otherwise stop, and it authorises one fresh R06-A2 through the existing `--retry-zero-dispatch` route. Earlier results stay under their original protocols. No task, prompt, model, cap, deadline or routing changed.

## Protocol amendment v1.7 (16 December 2026)

Status: approved by the owner and signed off in `DECISION_RULES.md` v0.9 on 16 December 2026; verified offline (487 tests); committed and tagged `focused-benchmark-pilot-v1.7`. Stage 2 runs still need separate owner authorisation. Nothing under `rlm/` or `vendor/` is modified.

- **RLM output cap 65,536.** Every RLM request, root and sub-call, in every domain, is sent with `max_completion_tokens` 65,536 instead of 32,768.
  - `proposed_limits.output_tokens` in `config.json` is the single source. The worker reads it from the configuration the host sends in its request, and the host refuses any worker request with another value.
  - The routing check still requires each endpoint's maximum to be at least the cap. The saved records show GPT-5 128,000, GPT-5-mini 360,000 and GPT-5.2 128,000.
  - Plain runs keep 125,000. The ledger's 128,000 hard limit is unchanged.
  - A larger cap means a larger reservation per request: $0.96 of output alone for GPT-5.2 and $0.69 for GPT-5, before input. A run is therefore denied (`run_budget`) sooner as its spend nears its cap.
- **RLM-only scope.** `not_run_positions` lists 7, 9, 11, 13, 15 and 17, the Stage 2 plain positions. They are context only and are never run: `run` and `preflight` refuse them, and the "every earlier run attempted" check skips them.
  - The 30-position numbering, the task order, labels, lock names, retry rules, ledger and evidence packs are unchanged.
  - A later run still blocks the retry of an earlier one.
  - `order` shows listed positions as "context only, not run".
- **Stage gate and reviews.** `approved_max_stage` is 2. Owner reviews are due after runs 1, 2, 4, 8, 10 and 12, so R10 waits for `review-ok 8`, R12 for `review-ok 10`, and R14 for `review-ok 12`.
- **Spending.** `approved_spending_usd` stays $18. The worst case for R08, R10 and R12 at their run caps is $11, taking exposure to about $15.77 of $18. R14, R16 and R18 are held back by the review after run 12 and by spending.
- **Ledger save retry.** Windows refused a replace of `ledger.json` once (`PermissionError`) under concurrent dispatch in the offline suite. `PersistentLedger.save` now retries only that write and replace of the state already in memory: up to 5 times, 1.55 s in all, under the ledger lock throughout. No accounting step runs again. Each retry appears in the console (and so in the evidence pack's `console.txt`) and, for RLM runs, as `ledger_save_retried` in `host.jsonl`. If the last attempt fails, the temporary file is removed and the error stops the run as before.
- **Workflow.** Run `selftest`, then `preflight`, then `run`. Stage 2 order: `rlm` runs at positions 8 (Pairs `18`), 10 (Math `conditional_easy_6`) and 12 (CS `HM_easy_21`), each followed by its owner review.
- **Comparability.** Pilot RLM runs used 32,768 and are reported separately. A pattern seen in both is recorded as "seen under two cap settings". See `DECISION_RULES.md` §7 and §9.

## Implementation and files

All additions are under `experiments/focused_benchmark/` in `D:\iit\4th Year\FYP\RLM\rlm-focused-benchmark`, branch `experiment/focused-benchmark-investigation`. The unchanged official source baseline is `e11f1a8f8ee4490686e16dd6463233abe08a07eb`, retained through the existing `baseline-official-rlm-20261210` tag. The setup was preserved in commit `71239f0`; the pre-pilot changes are in commit `bd72d3d`, tagged `focused-benchmark-pilot-v1`. The authentication fixes are in commit `b814d5e`, tagged `focused-benchmark-pilot-v1.1`. The v1.2 amendment is in commit `4435efd`, tagged `focused-benchmark-pilot-v1.2`. The v1.3 amendment is in commit `51dd340`, tagged `focused-benchmark-pilot-v1.3`. The v1.4 amendment is in commit `839f01e`, tagged `focused-benchmark-pilot-v1.4`. The v1.5 amendment is in the commit tagged `focused-benchmark-pilot-v1.5`.

| Added files | Purpose |
|---|---|
| `acquire.py`, `sources.json` | Public revision-pinned acquisition, source and derived-data hashes, provenance checks |
| `data.py`, `samples.json` | Public-input adapter, preserved ordered samples and pilot identities |
| `evaluate.py`, `vendor/` | Independent pinned evaluators; upstream source bytes and licenses preserved |
| `runtime.py`, `observation.py`, `worker.py` | Native RLM execution through a credential-free transport seam; passive events and restricted entry point |
| `isolation.py`, `temp_permissions.py`, `guard.py` | Windows AppContainer/Job boundary, allowlisted staging, scratch permissions, supplementary offline audit guard |
| `runner.py`, `accounting.py`, `provider_transport.py` | Host broker, run manifests, plain baseline, reservations/accounting, closed host HTTP seam |
| `config.json`, `common.py`, `REUSE.json` | Approved technical values, Stage 1 gates and spending, stage tag and owner review checkpoints; local paths and generic reuse provenance |
| `live.py` | Operator-run live entry point: fixed 30-run order, persistent campaign ledger, once-only run locks, owner review checkpoints, hidden key prompt, independent evaluation and leak scan; operator-only reconciliation and stale-lock recovery |
| `evidence.py` | Post-run evidence pack per live run, built only from saved records |
| `DECISION_RULES.md` | Owner-signed contribution-selection rules, committed before any focused benchmark result |
| `verify.py`, `tests/` | Scripted fake-model, evaluator, identity, funding, accounting, live entry point and actual Windows boundary checks |
| `connectivity.py`, `connectivity_retry.py` | Historical one-shot host-only connectivity handoffs; durable local locks prevent automatic replay |
| `requirements.in`, `requirements.lock` | Experiment-only dependencies, constrained against the existing official installation |
| `.gitignore`, `.gitattributes`, package `__init__.py` files, this README | Ignore private runtime artifacts, preserve exact vendored bytes and document review status |

Ignored `.local/` holds acquired source data, evaluator-only truth, public inputs, tokenizer cache, staged runtimes, fake-run records and verification evidence. It is not a historical-result import. No existing tracked repository files were modified; official `rlm/`, tests, `pyproject.toml`, `uv.lock` and root README remain unchanged. The dedicated virtual environment now has 71 compatible packages; the extra dependencies have their own lock.

Native RLM supplies prompts, REPL semantics, recursion, helper routing, depth-limit fallback, iteration handling, output formatting/truncation, finalization, reserved-variable handling, usage types and trajectory logging. The official source is copied byte-for-byte into the restricted payload. No decomposition advice, strategy validator, corrective feedback or RootCheck intervention is installed.

`REUSE.json` identifies generic observer, Windows launcher/API and scratch-permission functionality selectively adapted from historical commit `bc261c7b6db58cc1d95a5847f7bc4cbd82b2bc08`. Task contracts, research validation, experimental overlays, results and authorization state were excluded. Observation adds causal node/action/batch identifiers, raw code/stdout/stderr, safe builtin snapshots, finalization paths, actual returns and the exact subsequently delivered model requests. It does not serialize arbitrary user objects or invoke their `repr`.

## Pinned benchmark and evaluator identities

| Component | Repository and immutable revision |
|---|---|
| Published OOLONG-Pairs, nominal 32,768 | `mit-oasys/oolong-pairs` HF, `d1e1522b86ac0c169bbc890b0471408aaa29e8fa`, `data/oolong-pairs-32768.json` |
| OOLONG context | `oolongbench/oolong-synth` HF, `81d2f8d9349f6ff329d695f9be494051e9f05cb9`, validation / `trec_coarse` / `context_len=32768` |
| Author-maintained Pairs F1 scorer | `alexzhang13/spec-ptc`, `9b78b7d6ceeaf8afd1557c4e3a999ce653fc0e17`, `benchmark/oolong_campaign/data.py` |
| LongCoT-mini populations | `LongHorizonReasoning/longcot` HF, `7f9948570f5239f0f3697c6c9793b4866860c681`, `data/math/easy.parquet` and `data/cs/easy.parquet` |
| LongCoT independent evaluators and cross-check data | `LongHorizonReasoning/longcot` GitHub, `fb9649423f15f5b0091f8e988b100596cac592ca`, `src/_verify/`, `src/_parsing.py`, `src/_types.py` |

Exact source URLs, SHA-256 hashes, sizes and generated input/gold hashes are in `sources.json`. The scoped `.gitattributes` disables line-ending conversion for vendored evaluators and licenses so a Windows checkout preserves their pinned hashes. All 102 Mathematics and 100 CS rows matched the pinned GitHub data in identity, prompt, decoded answer and template. No benchmark generator was reimplemented.

The pinned OOLONG validation data has 50 matching rows with two distinct contexts, contrary to the card's single-context statement. The selected context is the first matching row, ID `15000200`, following the author loader. Its SHA-256 is `4d761ff162fc69b1f1a182a46bfb56b5704f1e8d622b4dc645ed5ead865ce619`; labelled truth has SHA-256 `005ba514b8c60b4dddc6e5ba95020a451ec7cc30fcd879d4c69d8ae08527f5d5`. Released question 1's 8,001 answer pairs independently agree with this labelled context. This is a binding consistency check, not regeneration of released answers. Nine pinned Parquet shards were inspected using HTTP range reads; full large shard copies were unnecessary. The inventory is retained locally.

The chosen text is unchanged: 76,803 UTF-8 bytes and 22,922 `o200k_base` tokens. 32,768 is the published nominal context bucket, not a promise of exactly that many tokens under the selected models' tokenizer. There is no padding, trimming or context-length substitution.

Pairs scoring retains the author's set F1, including duplicate/reversed-pair/empty-answer behavior. Scoring functions are extracted from the exact source through AST selection to avoid pulling in its unrelated dataset loader. CS uses the pinned template-specific verifier. Mathematics uses the pinned deterministic parsing/comparison with the paid fallback disabled; unresolved or textual-equivalence cases receive `score: null`, alongside the author's deterministic boolean. They must be reported separately from confirmed incorrect answers. Raw model returns are preserved.

## Preserved samples and pilots

Procedure: sort each complete eligible population lexicographically by string ID, then independently call `random.Random(20261210).sample(population, 5)`. No exclusions, difficulty balancing or result-based resampling. Inputs and ordered IDs are hashed in `samples.json`. The first task in each row is its pilot.

| Population | Eligible | Selected IDs in order | Pilot |
|---|---:|---|---|
| OOLONG-Pairs | 20 | `7`, `18`, `5`, `9`, `16` | `7` |
| Mathematics easy / mini | 102 | `dag_first_easy_2`, `conditional_easy_6`, `dag_first_easy_11`, `dag_first_easy_10`, `conditional_easy_18` | `dag_first_easy_2` |
| CS easy / mini | 100 | `HM_easy_50`, `HM_easy_21`, `HM_easy_42`, `HM_easy_41`, `HM_easy_15` | `HM_easy_50` |

The released easy CS population is HM-only, so these tasks do not establish coverage of other CS templates. Off-sample fixture checks cover integer/list evaluator dispatch without changing the sample.

## Approved technical configuration and financial limits

| Domain | Root and plain model | Helper model | Reasoning | RLM / plain run ceiling | Deadline |
|---|---|---|---|---|---|
| Pairs | `openai/gpt-5` | `openai/gpt-5-mini` | medium | $2 / $1.60 | 1,800 s |
| Mathematics | `openai/gpt-5.2` | `openai/gpt-5.2` | high | $4.50 / $2 | 3,600 s |
| CS | `openai/gpt-5.2` | `openai/gpt-5.2` | high | $4.50 / $2 | 3,600 s |

Use native depth 2 and 30 iterations per RLM node, sequential benchmark execution, recursive concurrency 1 and host dispatch concurrency 8 (1 until v1.3). Genuine recursive children retain native root-model selection; default plain helpers and depth-limit fallbacks use native other-backend routing. Explicit allowed model selection follows native behavior. No prompt replacement, compaction, persistence, streaming, speculative execution or orchestrator.

RLM request completion ceiling: 32,768 tokens, including reasoning. Plain baseline: one direct full-task request with the same root model/effort, no RLM system prompt/tools, and 125,000 completion tokens. Seed is 20261210; temperature/top-p are omitted. Provider routing is set per model by the host (`provider_only`): Azure for GPT-5 and GPT-5-mini, OpenAI for GPT-5.2; no fallbacks; required-parameter enforcement. The worker cannot choose the provider, and requests never set a service tier. Seed support is not a determinism guarantee.

Per run: 1,200 requests for RLM runs and 64 for plain runs (64 for both until v1.3), 1,000,000 total tokens, prompt estimate ceiling 270,000. Financial reservations use a conservative UTF-8 bound capped at 272,000 accepted input tokens, full output exposure, provisional uncached prices and 5% margin. Reasoning tokens are a completion-token subset; zero provider cost is valid. Unknown or unverifiable cost/usage retains reservations and halts further dispatch; contradictory token details with a verified cost are recorded and reconciled (see "Protocol amendment v1.3"). Both spent and outstanding reservations count against shared campaign exposure; stricter per-domain ceilings still apply to a shared ledger. Censored/infrastructure failures retain the observed prefix and are not converted to incorrect task scores.

The per-run ceilings above are safeguards, not expected expenditures. Stage 1 spending of up to $18 is approved; $85 remains a provisional full-investigation ceiling, subject to review after the pilot. Funding for later stages is approved separately. Live runs use one shared ledger whose ceiling never exceeds approved actual spending; prior unknown exposure stays reserved until reconciled. There is no automatic campaign runner or crash-resume mechanism. The historical `proposed_limits` key is retained in `config.json` without altering technical values.

These are focused observations, not an exact replication of the paper's result tables: five tasks per population, one published Pairs length, these pinned release/evaluator versions, the approved official implementation and prompts, the approved model/routing/token settings and provisional additional host resource limits, Windows isolation and deterministic-only Mathematics evaluation define this experiment. No claim is made that these equal every paper-era model setting, private artifact or evaluation procedure.

## Staged exploratory investigation

The 15 predetermined distinct tasks permit at most 30 paired-condition runs. Each stage extends the same sampled order and retains both RLM and plain conditions.

| Stage | Tasks per domain, cumulative | Runs, cumulative | Sum of configured run ceilings, calculated |
|---|---:|---:|---:|
| 1 | 1 | 6 (3 RLM, 3 plain) | $16.60, within planned $18 pilot safeguard |
| 2 | 3 | 18 | $49.80 |
| 3, if needed | 5 | 30 | $83.00 |

After Stage 1, review operational feasibility, infrastructure censoring and observed resource use. After Stage 2, review whether evidence adequately characterizes meaningful execution-strategy failures before deciding whether Stage 3 is needed. Record continuation/stopping rationale. Never replace, omit or reorder predetermined tasks in response to favourable or unfavourable outcomes. Preserve successful, failed, censored and operationally blocked observations. This is exploratory failure characterization, not a benchmark-wide statistical performance evaluation. Only Stage 1 is approved now (`approved_max_stage: 1`).

The original LongCoT paper-era sub-model configuration could not be fully established from available sources; using GPT-5.2 for root, helpers and recursive children is an explicit experimental condition. This remains a paper-informed investigation, not an exact reproduction of the [original RLM paper](https://arxiv.org/abs/2512.24601v3).

Published paper costs describe the paper's own configurations, not expected costs for this LongCoT setup. Provider unit prices in `accounting.py` are reservation assumptions checked against the tiny connectivity responses, not a benchmark cost forecast. The stage totals above are arithmetic sums of configured maximum run ceilings. Conservative uncached token bounds and 5% reservation margin are assumptions; no benchmark-scale cost estimate has been verified.

## Host resource limits and non-interference

Additional host-enforced limits remain provisional until pilot-scale behavior is observed. Run 2 was the first such observation; v1.3 raised the RLM request limit and host dispatch concurrency accordingly. Approved conditions: 1,200 requests per RLM run and 64 per plain run, and 1,000,000 total tokens per run; 270,000-token prompt estimate admission, conservative 272,000-token financial input bound; 32,768 RLM / 125,000 plain completion tokens; Pairs 1,800 s and Mathematics/CS 3,600 s; each provider request bounded only by the run's absolute deadline (v1.4; until then at most 600 s), with a 600 s advisory that is recorded and never enforced; 2 GiB process memory; one Windows process; sequential runs, provider dispatch of up to 8 requests at once with admission one at a time, and native recursive concurrency 1. The offline helper's default 30 s timeout is for small fixtures, not the benchmark deadline; future authorized run calls must select the documented domain deadline.

Native RLM depth/iteration termination, helper fallback at the depth limit, reserved-variable handling, restricted LocalREPL builtins and native output/history truncation remain unchanged. Filesystem/network/process/UI restrictions, no inherited handles, sanitized environment, AppContainer capabilities, JSON bounds and isolated evaluator are explicit experimental/security conditions. There is no scratch disk quota. Native execution exceptions may be part of natural RLM behavior under these conditions; host resource stops are recorded separately.

Host financial/request/token/input/deadline stops propagate out of the broker and terminate the restricted worker. No fabricated provider error is delivered, no recovery prompt is injected, and the host does not call native default finalization after interruption. Job memory-limit notifications are consumed by the existing launcher and cause external termination before further model dispatch, rather than allowing a memory-limit failure to become model feedback. Request deadlines also shut down a blocked HTTP socket; live DNS/cancellation/billing semantics remain unverified.

Interrupted runs receive `resource_censored` with a specific reason, available worker trajectory, host dispatch/delivery prefix, token/cost/reservation ledger, elapsed time, and memory limit/peak usage when supplied by the Job notification. Missing provider usage/cost retains reservations and stops dispatch. Naturally completed successes/failures, evaluator-unresolved Mathematics, resource-censored trajectories and operational infrastructure failures remain separate. A censored trajectory shows behavior only up to interruption; it does not establish how the RLM would naturally have completed.

A once-per-run host-only warning is recorded at 50% of the per-run cap using spent plus outstanding reserved exposure. The warning is in the host ledger, never the model's inputs, output or REPL namespace. It can trigger before actual billed spend reaches 50% because reservations are conservative; it does not stop the model.

Before any future live run, full-run admission requires explicit actual spending authorization plus available-credit evidence checked within five minutes (`provider_balance` or `operator_verified_balance`). Verified available credits less outstanding reservations, and authorized remaining budget less spent/reserved exposure, must each cover the entire configured run cap. No partial-cap run is silently admitted. The check never discovers credentials or fetches a balance by itself. The live gates are open for Stage 1 only; see "Live runs" below.

## Live runs (Stage 1 approved)

Live runs start only from the clean commit tagged with the tag in `stage_tag`, which also contains the owner-signed `DECISION_RULES.md`. The operator runs each command in their own PowerShell console from the worktree root, because the hidden key prompt needs a real console.

**Rule (v1.8).** Virtual environments are disposable. Experimental evidence, verification records and reproducibility artefacts must be stored independently of virtual environments. Never run uv run, uv sync or bare python in this worktree. Use the full interpreter path.

```powershell
$py = "D:\iit\4th Year\FYP\RLM\envs\rootcheck-py312\Scripts\python.exe"
$live = "import sys; from pathlib import Path; sys.path.insert(0,str(Path.cwd())); from experiments.focused_benchmark.live import main; raise SystemExit(main())"
& $py -I -B -c $live order            # all 30 runs, approval and attempt state
& $py -I -B -c $live init-ledger      # once only
& $py -I -B -c $live preflight pairs 7 plain   # every check, nothing written
& $py -I -B -c $live run pairs 7 plain
& $py -I -B -c $live review-ok 1      # owner sign-off after runs 1, 2, 4, 8, 10 and 12 (v1.7)
& $py -I -B -c $live reconcile request-00002 --actual-usd 0.0213 --note "Activity page"
& $py -I -B -c $live recover-stale-lock   # only after a crash; asks first
& $py -I -B -c $live selftest [TASK_ID ...]   # v1.6: offline, no key, no cost; run before preflight
```

The last two are the operator's recovery path; see "If a run stops the campaign". Neither runs automatically.

Each `run` call:

1. Checks the gates, that the run is in the fixed order and an approved stage, that HEAD is the clean tagged commit, that every earlier run was attempted and no later one started, and that the owner reviews due so far are recorded. Then it runs the **routing check** (below). Any failure stops before a prompt or lock.
2. Holds `.local/live/active.lock`, so only one run proceeds at a time. A lock left by a crash blocks further runs until the owner moves it aside with `recover-stale-lock`.
3. Loads the campaign ledger. A stopped ledger (unknown usage) refuses every run, naming the tickets at fault, until the operator reconciles them.
4. Gets the OpenRouter key: from the key file named by `ROOTCHECK_KEY_FILE`, if that is set (see "Key file" below), otherwise from the hidden prompt. The key is held in memory only, never written, printed or logged. `outcome.json` records only `key_source` (`file` or `prompt`). It checks the key at once with OpenRouter's free key-information request (`GET /api/v1/key`: no model call, no cost; only the HTTP status is kept, in the run lock). On HTTP 401 or 403 it stops with "key not recognised - paste again"; on any other status except 200 it also stops. Either way, no run lock or ledger reservation is made. It then asks for the available credit balance just read from the OpenRouter dashboard. The balance is recorded as `operator_verified_balance`, timed at entry. Admission requires it to be at most 300 s old and to cover the full run cap plus outstanding reservations.
5. Creates the run's once-only lock in `.local/live/locks/`, then runs the existing RLM or plain path with the domain deadline (Pairs 1,800 s; Mathematics and CS 3,600 s). Every provider reply is screened by the host before it can reach the model or the evaluator (see "Provider replies").
6. Scores the answer in the separate restricted evaluator and writes `outcome.json`.
7. Scans for the key and builds the evidence pack (below).

**Routing check.** For every model the run uses (plain: the root model; RLM: root and helper), the launcher reads OpenRouter's free public endpoint listing (`GET /api/v1/models/<model>/endpoints`, no key sent). This happens before the key prompt, any lock or any ledger change. An endpoint from an allowed provider (`provider_only`, matched on the base of its `tag`) must meet all of these:

- its name ends with the pinned snapshot (`served_snapshots`);
- `status` is 0;
- it supports `seed`, `reasoning_effort`, and `max_completion_tokens` or `max_tokens` (OpenRouter accepts either name);
- its maximum completion is at least the run's cap (plain 125,000; RLM 32,768);
- its maximum prompt is unstated or at least 272,000;
- its prices are no higher than those in `accounting.py`;
- its service tier is standard (not flex or priority).

If none does, the run stops with a message naming the model and each failed condition. A summary (endpoint, tag, prices, limits, UTC time and the SHA-256 of the listing) goes in the run lock as `routing_check`. The check cannot see account settings such as privacy or provider lists, so a refusal at the first request is still possible; see "Provider replies".

**Preflight.** `preflight DOMAIN TASK CONDITION` (with the same retry options as `run`) performs every refusal check of `run` without starting it. It prints `PASS`, `FAIL` or `SKIP` for each: gates; order and stage; HEAD; run sequence; owner reviews; no `active.lock`; the campaign ledger, read without writing; whether the campaign is stopped; attempt and retry eligibility; routing; key (source, format and the free key check); funding (asks for the balance). It takes no lock, makes no ticket and writes no file. An open reservation is marked unknown in memory only, as `run` would mark it.

**Provider replies.** The host classifies each reply before it is used:

| Reply | Recorded as | Retry |
|---|---|---|
| HTTP 401 or 403, no usage and no choices | `infrastructure_blocked` / `auth_rejected` | `--retry-pre-model-refusal` |
| HTTP 404 with a routing failure (`failed_routing_step`, or "No allowed providers"), no usage and no choices | `infrastructure_blocked` / `provider_unavailable` | `--retry-pre-model-refusal` |
| HTTP 402, 429 or 5xx on the run's **first** request, no usage and no choices | `infrastructure_blocked` / `payment_required`, `rate_limited` or `provider_error` | `--retry-pre-model-refusal` |
| HTTP 402, 429 or 5xx later in a run | `resource_censored` / `missing_usage_or_cost` | never |
| HTTP 400 `content_filter` (Azure refused the prompt), no usage and no choices | `infrastructure_blocked` / `content_filtered`; flagged in `result.json` and `summary.md` | never: the content would be refused again |
| HTTP 200 with `finish_reason: content_filter` (Azure filtered the completion) | the run continues as native behaviour; flagged in `result.json` and `summary.md` | not applicable |
| A reply served by a provider outside `provider_only`, another snapshot, a tier other than standard or default, or without routing metadata | `infrastructure_blocked` / `provider_identity_mismatch`; the cost is reconciled as usual and the reply is not delivered to the model or evaluated | never |

A refusal before model work leaves its ticket `usage_unknown` and stops the campaign, because only the operator can confirm the cost. To continue:

1. Check the OpenRouter Activity page for that request.
2. Record the cost, `0` if nothing was charged: `reconcile request-00003 --actual-usd 0 --note "Activity page: not charged"`.
3. Optionally run `preflight` with the retry option, then rerun the same run with `--retry-pre-model-refusal`, for example `run pairs 7 plain --retry-pre-model-refusal`.

Content-filter events are a provider safety filter, not a strategy fault, and are reported separately. A provider identity mismatch stops that run only; the campaign is not stopped, because the cost is known. The next run's routing check and first reply are checked again.

**Key file (optional).** To avoid pasting the key, keep it in a file outside this repository and name that file in `ROOTCHECK_KEY_FILE` for the current console only:

```powershell
$env:ROOTCHECK_KEY_FILE = "D:\iit\4th Year\FYP\secrets\openrouter-key.txt"   # outside the repo
& $py -I -B -c $live run pairs 7 plain --retry-pre-model-refusal
Remove-Item Env:ROOTCHECK_KEY_FILE                                              # when finished
```

- **Location:** the file must not be inside the repository. Any path that resolves inside it is refused, including a relative path or a link pointing back into it.
- **Reading:** surrounding spaces and line breaks are stripped. A missing file stops the run; there is no silent fall-back to the prompt. If the variable is unset or empty, the hidden prompt is used.
- **Same checks:** a key from the file goes through the same checks as a pasted one: format, then the free `GET /api/v1/key`, where HTTP 401 or 403 stops with "key not recognised - check the key file".
- **Records:** neither the key nor the file's path is recorded, and the leak scan is unchanged.
- **Protection:** keep the file readable only by your Windows account. It holds a live credential.

**Ledger.** `.local/live/ledger.json` is the one shared campaign ledger; its ceiling follows `approved_spending_usd`. `init-ledger` carries the unresolved $0.016128 connectivity reservation from `.local/connectivity-20261210/ledger.json` as an outstanding reservation; it is never released automatically. The ledger is saved after every change, so a reservation is on disk before each provider dispatch. An open reservation found on loading (a run that ended without reconciling) is marked unknown and stops the campaign.

**Retries.** There is no automatic retry. A run has at most **3 attempts** in total, and is retried only if no later run has started (except an authorised environment-fault retry, below), on one of four grounds the operator names for the latest attempt:

- `--retry-zero-dispatch`: the latest attempt made zero provider dispatches (no ledger reservation for it).
- `--retry-pre-model-refusal`: every reply of the latest attempt was a retryable refusal before model work (the rows marked `--retry-pre-model-refusal` under "Provider replies").
- `--retry-harness-fault ID` (v1.3): the latest attempt is listed under `harness_faults[ID].run_ids` in `config.json` and its `failure.json` reason equals the fault's `reason`; the current `stage_tag` equals the fault's `fixed_in_tag`; and the run has not had a harness-fault retry before. It is allowed once per run, may follow model work, and still needs a reconciled ledger and a funded run cap. The retry records `"reason": "harness_fault"` and the fault ID. Registered faults: HF-01 (run 2 attempt 1, fixed in `focused-benchmark-pilot-v1.3`) and HF-02 (run 3 attempt 1, fixed in `focused-benchmark-pilot-v1.4`) and HF-03 (run 4 attempt 1, the R04-A1 provider-error failure, fixed in `focused-benchmark-pilot-v1.5`).
- `--retry-environment-fault` (v1.8): the latest attempt meets the common environment-fault rule (`environment_fault_rule` in `config.json`; `DECISION_RULES.md` v1.0, "Protocol amendment v1.8"), and the owner has authorised exactly this attempt with `authorise-retry`. Eligibility alone never starts a run. At most one environment-fault retry per run. It is the only route that may follow a later run. At the start, the key check must take under 1 s, or the run is refused. An environment fault is never registered or reported as a harness fault.

The owner's authorisation is separate and write-once. `authorise-retry` prints the terms and the eligibility result, and writes `.local/live/retry-authorisations/<position>-a<attempt>.json` only after the owner types AUTHORISE. It is bound to the position, domain, task, condition, attempt, `retry_of`, stage tag, run cap, deadline and rule hash. It is used once: a `.used.json` marker is written after the funding check and just before the attempt lock. Run `preflight` with the same flag first:

```powershell
& $py -I -B -c $live authorise-retry POSITION                                 # owner only; asks for AUTHORISE
& $py -I -B -c $live preflight DOMAIN TASK CONDITION --retry-environment-fault   # every check, nothing written
& $py -I -B -c $live run DOMAIN TASK CONDITION --retry-environment-fault
```

For the first two grounds, every earlier attempt must also have been one of them. This is judged from the saved replies (`response.json`, or `provider_response` lines in `host.jsonl`), not from the recorded status, so it also works for run 1's attempts, recorded before v1.1 and v1.2. Apart from a registered harness fault, a run with any reply that had usage or choices, or a content-filter refusal, is never retried.

The retry's lock, outcome and evidence pack record `retry_of`, the reason (`zero_provider_dispatches` or `pre_model_refusal`), the attempt number, the number of dispatches and `earlier_attempts`. For each earlier attempt that list gives the run ID, dispatches, each reply's ticket and HTTP status, the status recorded at the time and the status and reason as read now. For run 1, attempt 3 will record attempt 1 as `resource_censored`, read now as `infrastructure_blocked` / `auth_rejected`, and attempt 2 as `resource_censored`, read now as `infrastructure_blocked` / `provider_unavailable`.

**Records.** Run folders are `.local/runs/live-<position>-<domain>-<task>-<condition>-a<attempt>-<UTC time>-<random>`. `outcome.json` records the run identity, status (`completed`, `resource_censored`, `infrastructure_failed`, `infrastructure_blocked` (a refusal before model work, a content-filtered prompt or a provider identity mismatch; the reason is in `failure.json`), `operationally_blocked` or `rlm_operational_failure`), the evaluation without the raw answer (kept in `independent-evaluation.json`), `content_missing` for plain runs, ledger exposure, credit evidence and `leak_scan`. An empty plain answer is scored as `""` with `content_missing: true`; the raw response stays in `response.json`. After each run, the run folder and `.local/live/` are scanned for the key. `leak_scan` records only `leak_found` (true or false), never the key, a hash of it or the matching text.

**Evidence pack.** After each run has finished (never during it), the launcher builds `.local/evidence/<label>/`, for example `R01-S1-PAIRS-7-PLAIN` (`R` position, `S` stage; a retry adds `-A2` or `-A3`). It reads saved records only, writes a new folder that is never overwritten, and is then scanned for the key as well. A key found only in the pack stops with an error and records the leak in `outcome.json`.

| Pack file | Built from |
|---|---|
| `console.txt` | The launcher's own console lines (written by `live.py`, not a shell transcript), up to sealing the pack; the key is never printed |
| `query.txt`, `context.txt` | The public task input in `.local/inputs/`, hash-checked; no gold or labels |
| `output.txt` | Plain: the message content in `response.json`. RLM: the final answer in the worker `result.json`. Empty if there is none |
| `trace.jsonl` | RLM: `worker.jsonl` events, then `host.jsonl` events. Plain: `request.json` and `response.json`. Each line is tagged with its source; the two sequences are not interleaved |
| `trace.pretty.json` | The same events, indented, plus the native RLM trajectory from the worker `result.json` |
| `result.json` | Status from `outcome.json`; score from `independent-evaluation.json`; cost and requests from the campaign ledger tickets for the run; tokens and provider-reported cost from the saved provider responses; time from the run lock and `outcome.json`; censoring from `failure.json`, with `stop_class` from `outcome.json`; models, cap and deadline from `config.json`; `served` (providers, snapshots, service tiers, finish-reason counts and the content-filter flag) from the saved provider replies; `usage_anomalies`, `usage_anomaly_count` and `host_warnings` from the campaign ledger; the run's request limit from the ledger and its dispatch concurrency from `config.json` (1 for plain runs) |
| `evaluation.json` | `independent-evaluation.json` (gold-based scoring after the run), or `not_evaluated` with the reason |
| `summary.md` | The facts in `result.json`, including "Served by", "Content filter" (a flag notes it is a provider safety filter, not a strategy fault), "Usage metadata anomalies" and "Stop class", then empty owner sections: Root strategy; Key decisions and observations; Faults (Confirmed, Suspected, Indeterminate); Result; Interpretation; Conclusion; Open questions |
| `rlm_visualizer.jsonl` | RLM runs that returned only: the native trajectory from the worker `result.json`, written as `RLMLogger(log_dir=...)` writes it (one `metadata` line, then one `iteration` line per root iteration). The in-memory logger keeps no metadata time, so the first iteration's time stands in; the visualizer does not read it. Absent for plain runs and for RLM runs stopped before returning (their partial trace is in `trace.jsonl`) |
| `SHA256SUMS.txt` | SHA-256 of every other pack file |

The visualizer file is written after the run from saved records. The run itself is unchanged: no `log_dir`, `verbose` stays `False`, and nothing in `rlm/`, `runtime.py` or `visualizer/` changed.

### Viewing a trajectory in the official visualizer

Run the visualizer from a separate copy outside this worktree, so nothing here changes. `git archive` only reads the tagged commit. `npm ci` downloads packages from the npm registry and needs Node.js 20.9 or later.

```powershell
$tools = "D:\iit\4th Year\FYP\tools"
New-Item -ItemType Directory -Force $tools | Out-Null
git archive --format=zip -o "$tools\rlm-visualizer.zip" focused-benchmark-pilot-v1.2 visualizer
Expand-Archive "$tools\rlm-visualizer.zip" "$tools\rlm-visualizer"
Set-Location "$tools\rlm-visualizer\visualizer"
npm ci
npm run dev
```

Open http://localhost:3000, choose **Upload .jsonl** and pick `rlm_visualizer.jsonl` from the run's evidence pack. The browser reads the file locally. The demo list on the start page stays empty, because this copy has no logs of its own. Stop the server with Ctrl+C.

### Fixed run order

All 30 runs follow the sampled order: task rank, then Pairs, Mathematics, CS, with plain before RLM. Tasks are never replaced, skipped or reordered.

| # | Stage | Domain | Task | Condition | Run cap | Deadline |
|---:|---:|---|---|---|---:|---:|
| 1 | 1 | Pairs | `7` | plain | $1.60 | 1,800 s |
| 2 | 1 | Pairs | `7` | RLM | $2.00 | 1,800 s |
| 3 | 1 | Mathematics | `dag_first_easy_2` | plain | $2.00 | 3,600 s |
| 4 | 1 | Mathematics | `dag_first_easy_2` | RLM | $4.50 | 3,600 s |
| 5 | 1 | CS | `HM_easy_50` | plain | $2.00 | 3,600 s |
| 6 | 1 | CS | `HM_easy_50` | RLM | $4.50 | 3,600 s |
| 7 | 2 | Pairs | `18` | plain | $1.60 | 1,800 s |
| 8 | 2 | Pairs | `18` | RLM | $2.00 | 1,800 s |
| 9 | 2 | Mathematics | `conditional_easy_6` | plain | $2.00 | 3,600 s |
| 10 | 2 | Mathematics | `conditional_easy_6` | RLM | $4.50 | 3,600 s |
| 11 | 2 | CS | `HM_easy_21` | plain | $2.00 | 3,600 s |
| 12 | 2 | CS | `HM_easy_21` | RLM | $4.50 | 3,600 s |
| 13 | 2 | Pairs | `5` | plain | $1.60 | 1,800 s |
| 14 | 2 | Pairs | `5` | RLM | $2.00 | 1,800 s |
| 15 | 2 | Mathematics | `dag_first_easy_11` | plain | $2.00 | 3,600 s |
| 16 | 2 | Mathematics | `dag_first_easy_11` | RLM | $4.50 | 3,600 s |
| 17 | 2 | CS | `HM_easy_42` | plain | $2.00 | 3,600 s |
| 18 | 2 | CS | `HM_easy_42` | RLM | $4.50 | 3,600 s |
| 19 | 3 | Pairs | `9` | plain | $1.60 | 1,800 s |
| 20 | 3 | Pairs | `9` | RLM | $2.00 | 1,800 s |
| 21 | 3 | Mathematics | `dag_first_easy_10` | plain | $2.00 | 3,600 s |
| 22 | 3 | Mathematics | `dag_first_easy_10` | RLM | $4.50 | 3,600 s |
| 23 | 3 | CS | `HM_easy_41` | plain | $2.00 | 3,600 s |
| 24 | 3 | CS | `HM_easy_41` | RLM | $4.50 | 3,600 s |
| 25 | 3 | Pairs | `16` | plain | $1.60 | 1,800 s |
| 26 | 3 | Pairs | `16` | RLM | $2.00 | 1,800 s |
| 27 | 3 | Mathematics | `conditional_easy_18` | plain | $2.00 | 3,600 s |
| 28 | 3 | Mathematics | `conditional_easy_18` | RLM | $4.50 | 3,600 s |
| 29 | 3 | CS | `HM_easy_15` | plain | $2.00 | 3,600 s |
| 30 | 3 | CS | `HM_easy_15` | RLM | $4.50 | 3,600 s |

Stage 1 caps total $16.60; with the carried reservation, $16.616128 of the $18 ceiling. The owner reviews after runs 1, 2 and 4 (`review_after_runs`); the next run is refused until `review-ok` records that review. Run 6 ends Stage 1.

**v1.7 (RLM-only Stage 2):** positions 7, 9, 11, 13, 15 and 17 are context only and never run (`not_run_positions`). Reviews are due after runs 1, 2, 4, 8, 10 and 12. Stage 2 spending stays within the $18 ceiling for R08, R10 and R12; see "Protocol amendment v1.7". The paragraph below is the original v1 plan, kept as written.

**Stage 2** needs `approved_max_stage: 2`, a new `stage_tag`, enough `approved_spending_usd` for the cumulative caps ($49.80 plus outstanding reservations), a new commit and that tag. Open questions for Stage 2:

- Automatic balance reading (`provider_balance` from the provider) is not built; Stage 1 uses the operator-entered balance.
- Which runs need an owner review checkpoint.
- Whether to reconcile the carried $0.016128 reservation with `reconcile carried-request-00001`, if OpenRouter activity shows its cost. It does not block runs either way.

### If a run stops the campaign

The campaign stops when the ledger cannot confirm what a request cost. This happens when the provider's reply has no usage or cost, when a cost is invalid or larger than its reservation, when its token details contradict each other and its cost cannot be verified at the configured rates, or when a run ended (for example after a crash) with a reservation still open. Every later run is then refused. Nothing is fixed automatically. The steps below are for the operator.

1. **Read the refusal.** It names the stop reason and the tickets with unknown usage, for example `request-00007`. The same tickets show `"state": "usage_unknown"` in `.local/live/ledger.json`. Each ticket's `run_id` names its run.
2. **If the refusal is about `active.lock`** (a launcher crashed or was closed mid-run), first make sure no launcher window is still running. Then run `recover-stale-lock`. It shows what the lock holds and asks you to type `MOVE`. It moves the lock into `.local/live/stale-locks/` with a record of the move; it never deletes it. On the next start, any reservation still open is marked unknown, which leads to step 3.
3. **Find the actual cost.** Open the OpenRouter Activity page. Match each unknown ticket to its request using the run folder in `.local/runs/`. In `host.jsonl` (RLM runs), the `dispatch` line names the ticket and model, in order, and a `provider_response` line, if there is one, carries the generation `id` that the Activity page shows. Plain runs have one request: `request.json`, plus `response.json` if a reply arrived. The run's lock in `.local/live/locks/` gives its start time (UTC). Note the cost shown.
4. **Record it**, one ticket at a time: `reconcile TICKET --actual-usd X --note "what you saw"`. The ledger keeps your value, the UTC time, your note and the ticket's previous state as operator-verified evidence. It sets spent to X, the reservation to 0 and the state to `reconciled_by_operator`. Use `--actual-usd 0` if the Activity page shows the request was not billed. It refuses text that is not a number, NaN, infinity, negative values, unknown tickets, tickets not in `usage_unknown`, and any attempt while `active.lock` exists.
5. **Check that the stop cleared.** The command prints `stop_after` and the tickets still blocking. The stop clears only when no run ticket remains unknown. The carried connectivity ticket may stay unknown; it does not block. A stop for the campaign budget is never cleared this way.
6. **Decide what happens to the run.** Reconciling does not repeat the run. A run whose replies were all refusals before model work, or one stopped by a registered harness fault, may be retried (see "Retries"); any other run that dispatched to the provider is never retried. Its records and evidence pack stay as they are. After a crash the run has no `outcome.json` or evidence pack, only its raw records. The ledger keeps the reconciliation and every operator action in `operator_actions`. Continue with the next run in the fixed order.

## Offline evidence and protection checks

Initial implementation evidence: `.local/verification/deddbb8b2f8f44889bd6d4bdbd64b746/` (`tests.txt`, `tests.xml`, `summary.json`, `environment.json`, `input-sizes.json`, `export-scan.json`, `workspace.json`).

- **76 passed in 124.98 seconds:** 32 experiment checks and 44 selected official type/parsing/basic LocalREPL tests. No full external-service test suite was attempted.
- Seven control/observed scripted cases preserved exact provider request bodies and final answers: normal completion, helper use, genuine child plus depth-limit fallback, execution error/recovery, truncation, batched helpers and iteration-limit default finalization.
- All 15 selected canonical answers scored correctly through the separate restricted evaluator. Malformed/equivalence-uncertain math fixtures remained unresolved; the fallback judge was patched to fail if invoked.
- Real Windows probes denied private canary, evaluator truth and historical workspace file access, including a native `CreateFileW` bypass attempt. The worker lacked the synthetic parent-environment secret; child processes and unrelated host loopback access were denied. An infinite loop was externally terminated.
- Each RLM stage has an allowlisted read-only runtime and a fresh low-integrity scratch directory. Gold, labels, evaluator modules, source datasets, credentials and historical workspace content are absent. An independent evaluator has its own AppContainer identity and receives only its scoring case. No credentials are supplied to either worker.
- Job limits enforce one process, 2 GiB memory and kill-on-close; the host enforces deadlines. Registered profiles and stage grants are released after use. JSON mailbox reads are bounded, reject non-finite values, and reject reparse paths. No untrusted pickle is read.
- The host owns provider calls, reservation admission and accounting. Worker events are observational evidence, not trusted billing or security records. Host raw request/response/delivery events and ledger snapshots are separate.
- Live transport gates failed before the synthetic credential supplier could be called. No actual credential source was consulted. Offline audit guards blocked external DNS/connections and dotenv discovery; the only network exercised by tests was local IPC/boundary probing.
- Run export scans found no synthetic parent-secret or token-pattern leakage. Ruff check and format check passed for all 17 authored/adapted Python files; unchanged vendored sources are deliberately excluded. `uv pip check` confirmed all 71 packages compatible.
- The original research checkout remains on `feature/rootcheck-h2-poc` at `bc261c7b6db58cc1d95a5847f7bc4cbd82b2bc08`, with no tracked changes and the previously observed 83 untracked files. No writes were directed there. This is a Git/inventory preservation check, not a byte-by-byte audit of all historical artifacts.

To repeat the offline checks from this worktree with the prepared environment (`$py` as defined under "Live runs"):

```powershell
& $py -I -B -c "import sys; from pathlib import Path; sys.path.insert(0,str(Path.cwd())); from experiments.focused_benchmark.verify import main; raise SystemExit(main())"
```

`acquire.py` is an explicit public-download operation, not part of offline verification. It refuses to overwrite finalized source/sample manifests. Reacquisition belongs in a fresh copy and should be compared against these pins/hashes. `execute_offline_task` provides the small prepared RLM/plain plus independent-evaluation path using scripted outputs and an explicitly shared ledger; synthetic outputs are never benchmark evidence.

## Preservation verification on 2026-12-10

The finalization review passed the full 110-check offline suite (including 44 selected official tests) in 161.74 seconds. Final funding-block and explicit request-timeout recording corrections then passed all 12 focused resource regressions in 21.57 seconds. Ruff check/format and dependency consistency checks passed. These are offline checks with scripted completions, a mocked blocked HTTP socket and actual restricted Windows workers; no new inference or credential access occurred.

The focused tests exercised request-count denial, infinite execution, request timeout and Windows Job memory-limit notification. Each interrupted worker retained its trajectory prefix and precise censoring reason; no recovery/default-finalization provider call followed the host stop. The memory test used a smaller 192 MiB fixture limit to reject a 512 MiB allocation safely; the experimental default remains 2 GiB. Host-only 50% warnings, full-run available-credit/authorized-budget admission and pre-dispatch operational-block records were checked independently.

Local evidence: `.local/verification/cfd55d4a53fa45d7977ba822724f4fb0/` and `.local/finalization-20261210/resource-regressions/`. Source/sample hashes, all original connectivity/revalidation evidence, the baseline tag and historical checkout status were checked during Git preservation. Raw local records remain excluded from Git. The existing root hook was absent; equivalent focused lint/format checks ran explicitly, with exact vendored sources deliberately excluded from reformatting.

## Pre-pilot verification on 2026-12-11

The full offline suite passed: 154 tests (including 44 selected official tests and 41 checks of the live entry point, evidence packs, operator recovery and the visualizer file format) in 340.40 seconds, with scripted completions only and external networking denied by the audit guard. Ruff check and format check passed for all 25 authored Python files; vendored sources are excluded. Local evidence: `.local/verification/8764f6244b1e430bad900a7df3652be7/`. The live entry point checks use a synthetic key and balance, a transport that keeps the real gates but never opens a socket, run folders prefixed `offline-live-check-` and temporary evidence packs. They are not benchmark evidence.

After the authentication fixes and the optional key file (for `focused-benchmark-pilot-v1.1`), the full offline suite passed: 181 tests (68 live entry point checks) in 310.92 seconds. Local evidence: `.local/verification/397e7c3afe5340c69bbd4df93dc7b246/`. The new checks cover:

- the 401/403 classification;
- the key check refusing before any lock or reservation;
- the `auth_rejected` retry, including for a run recorded before the fix;
- refusal when the provider may have worked;
- the key file: used only from outside the repository, the same pre-check, nothing recorded but `key_source`, a loud failure for a missing file.

After the v1.2 amendment (for `focused-benchmark-pilot-v1.2`), the full offline suite passed: 240 tests (126 live entry point checks) in 467.28 seconds. Local evidence: `.local/verification/ff9d8a65e7a64037a1e0a80839ab05d5/`. The new checks cover the per-model routing and request bodies, the routing check against listings built from the 11 December captures, `preflight` writing nothing, the classification of every reply type above (including run 1 attempt 2's exact 404, first-request versus mid-run 402/429/5xx, and both content-filter cases), up to 3 attempts with run 1's actual history, and the served-identity check. One existing funding test built its credit evidence when the tests were collected; the longer suite reached it after the 300 s limit, so it now builds the evidence when it runs.

After the v1.3 amendment (for `focused-benchmark-pilot-v1.3`), the full offline suite passed: 305 tests (131 live entry point checks, 60 usage and dispatch checks) in 593.33 seconds, exit code 0, with the host kept awake. Local evidence: `.local/verification/fe63d184dbe54d04b9fed618898e1c40/`. The new checks cover the verified-cost rule (the exact R02 reply, the tolerance, cached pricing, unpriced components, a cost matching only completion + reasoning, all nine real replies), conservative token counting, back-pressure (including GPT-5.2 helpers under the $4.50 cap), bounded concurrent dispatch with correct reply mapping, draining on every kind of stop (including an identity mismatch mid-batch), the request limits per condition and domain, the saved run stop, `stop_class`, the mailbox re-read (including its stop at the run deadline and the deadline the host sends the worker) and the harness-fault retry rules. Two earlier full runs are kept as evidence of the process. The first (`.local/verification/490fc854ed90460298a23c20b08a4dbc/`) had 6 failures: one test expected the old `requests` record and was corrected; the other five were deadline stops after the host computer slept for about three hours during the run (Windows power log), so the run clock passed every deadline. The second (`.local/verification/f56b446b59774f1e917672495565c493/`) passed 300 tests before the mailbox deadline change.

After the v1.4 amendment (for `focused-benchmark-pilot-v1.4`), the full offline suite passed: 349 tests in 670.42 seconds, exit code 0, with the host kept awake. Local evidence: `.local/verification/86407f489a2f47988c12457dbfb43307/`. The 44 new checks (`tests/test_request_deadline.py`) use loopback servers only (127.0.0.1, plain HTTP and TLS with a throwaway certificate) and durations scaled to about one second. They cover the R03 defect (a TLS reply cut by the host during a chunked reply is `request_timeout` with `IncompleteRead` kept), failures without a host bound staying `infrastructure_failed`, the socket time-out and an operating-system time-out, the advisory recording without cutting, slow key reading, slow authorisation, a slow TLS handshake, a connection completed after the deadline, a back-pressure wait near the deadline, concurrent requests and the drain all ending by the deadline, a planted key never reaching any plain or RLM record, the plain run's admission limits, and the HF-02 retry gates (exact tag, once only, run ID, reason, before run 4; HF-01 unchanged). An earlier full run (`.local/verification/3a8d2bed8cd24e648021f63299228e24/`, 330 passed, 2 failed, 17 errors) is kept as evidence of the process: the certificate fixture depended on an installed `openssl.cnf` that one OpenSSL build on the host lacks, and two checks expected the event list before v1.4 added `request_failed`. Both were corrected.

Run manifests and the verification summary now find Python sources without walking `.local/` (the same files as before). Walking the growing `.local/staging` had delayed one test manifest by over 4 minutes, which could have pushed fresh credit evidence past its 300 s limit before admission. Lock-to-admission now takes under a second.

## Connectivity evidence preserved

Authentication succeeded through the non-inference key-information endpoint, followed by one small request each to GPT-5, GPT-5-mini and GPT-5.2 via OpenAI. All returned the requested model alias and `CONNECTIVITY_OK`, with `stop` / native `completed`, default service tier and no fallback. Medium/medium/high reasoning effort, seed 20261210 and a 1,024-token completion cap were accepted with required-parameter enforcement. One request per model does not prove effective reasoning effort or seed determinism; benchmark-sized context/completion behavior remains untested.

OpenRouter's public [GPT-5.2 endpoint catalogue](https://openrouter.ai/api/v1/models/openai/gpt-5.2/endpoints) explicitly identifies `OpenAI | openai/gpt-5.2-20251211` under `model_id: openai/gpt-5.2`. [OpenAI documentation](https://developers.openai.com/api/docs/models/gpt-5.2) gives the corresponding dashed snapshot `gpt-5.2-2025-12-11`. The validator now admits only that exact compact-date selected endpoint for GPT-5.2; provider, served-model and other route checks are unchanged. Three recorded responses passed offline revalidation; 34 focused checks passed during that correction.

Provider-reported connectivity cost is $0.00197025. The prior authentication-failed attempt retains its unresolved $0.016128 reservation. Cumulative spent plus held exposure is $0.01809825 against the historical connectivity-only $0.50 cap. The key-information endpoint did not verify account balance; no historical account-balance report is treated as current funding evidence. Connectivity spending does not authorize benchmark spending. No credentials, raw connectivity returns, account metadata or local authorization records belong in Git.

Original failed/accepted responses, ledgers, handoffs, locks, endpoint catalogue capture, all 19 original file hashes and subsequent revalidation remain intact in `.local/connectivity-20261210/`, `.local/connectivity-20261210-retry-1/` and `.local/connectivity-identity-review-20261210/`. These are private local evidence, not source fixtures or publishable experimental results. Historical connectivity handoffs retain the hash of their pre-finalization configuration and durable entry locks; they are not an authorization path for new calls after finalization.

## Remaining limitations and steps before the first paid run

Live model availability/routing and small-response accounting were verified only by the preserved connectivity calls. Benchmark-scale strategy, latency, context admission, 32,768/125,000 completion ceilings, resource adequacy, interrupted-call billing and remote timeout behavior remain unverified. Reservations are client controls, not a provider-enforced account spending limit. Unknown exposure requires reconciliation. Worker-authored traces are not trusted billing/security records. Restriction probes are evidence of the tested boundary, not proof against every Windows exploit. Mathematical parser/format uncertainty remains explicit; no paid judge or replacement evaluator is introduced.

1. Done: pre-pilot commit `bd72d3d`, tagged `focused-benchmark-pilot-v1`; authentication fixes `b814d5e`, tagged `focused-benchmark-pilot-v1.1`; provider amendment `4435efd`, tagged `focused-benchmark-pilot-v1.2`; all pushed. Run 1 attempts 1 and 2 reconciled at $0; run 1 attempt 3 (plain) completed under v1.2; run 2 attempt 1 (RLM) was censored by harness fault HF-01.
2. Done: owner review of v1.3 and initials on the v0.5 row of `DECISION_RULES.md` (12 December 2026); commit and tag `focused-benchmark-pilot-v1.3`; run 2's helper ticket reconciled; run 2 attempt 2 (RLM, `--retry-harness-fault HF-01`) completed and was scored; owner review after run 2 recorded.
3. Done: run 3 attempt 1 (plain) ended `infrastructure_failed` (`IncompleteRead`, HF-02); its ticket `request-00017` was reconciled at $0.0929425 from OpenRouter's records, which cleared the stop.
4. Owner review of v1.4 and initials on the v0.6 row of `DECISION_RULES.md`; commit and tag `focused-benchmark-pilot-v1.4`.
5. Run `preflight math dag_first_easy_2 plain --retry-harness-fault HF-02`, then `run math dag_first_easy_2 plain --retry-harness-fault HF-02` (attempt 2), before run 4.
6. Continue Stage 1 in the fixed order, with owner review after run 4. Plan Stage 2's Pairs runs to finish before 9 February 2027. Retain every observation and review the continuation criteria before any later stage.

Stop point: run 1 attempt 3 (plain) and run 2 attempt 2 (RLM) completed and were scored; run 3 attempt 1 (plain) ended `infrastructure_failed` after 608.7 s; the 600 s per-request limit is strongly supported as having ended its one request.
