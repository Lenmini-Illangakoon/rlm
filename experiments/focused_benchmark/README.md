# Focused benchmark implementation and offline verification

Status: technical configuration and planned per-run/pilot ceilings approved on 2026-12-10; all benchmark stages remain paused. Implementation, offline verification, limited live connectivity verification and the exact endpoint identity correction are approved for Git preservation. `config.json` retains `live_enabled: false` and `approved_spending_usd: "0"`. Approval of settings is not approval to execute or spend. No additional provider requests or credential access accompany finalization.

## Implementation and files

All additions are under `experiments/focused_benchmark/` in `D:\iit\4th Year\FYP\RLM\rlm-focused-benchmark`, branch `experiment/focused-benchmark-investigation`. The unchanged official source baseline is `e11f1a8f8ee4490686e16dd6463233abe08a07eb`, retained through the existing `baseline-official-rlm-20261210` tag. The setup is preserved in a later focused-branch commit; no pilot freeze tag is created.

| Added files | Purpose |
|---|---|
| `acquire.py`, `sources.json` | Public revision-pinned acquisition, source and derived-data hashes, provenance checks |
| `data.py`, `samples.json` | Public-input adapter, preserved ordered samples and pilot identities |
| `evaluate.py`, `vendor/` | Independent pinned evaluators; upstream source bytes and licenses preserved |
| `runtime.py`, `observation.py`, `worker.py` | Native RLM execution through a credential-free transport seam; passive events and restricted entry point |
| `isolation.py`, `temp_permissions.py`, `guard.py` | Windows AppContainer/Job boundary, allowlisted staging, scratch permissions, supplementary offline audit guard |
| `runner.py`, `accounting.py`, `provider_transport.py` | Host broker, run manifests, plain baseline, reservations/accounting, closed host HTTP seam |
| `config.json`, `common.py`, `REUSE.json` | Approved technical/planned financial values with closed execution gates; local paths and generic reuse provenance |
| `verify.py`, `tests/` | Scripted fake-model, evaluator, identity, funding, accounting and actual Windows boundary checks |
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

## Approved technical configuration and planned financial limits; execution disabled

| Domain | Root and plain model | Helper model | Reasoning | RLM / plain run ceiling | Deadline |
|---|---|---|---|---|---|
| Pairs | `openai/gpt-5` | `openai/gpt-5-mini` | medium | $2 / $1.60 | 1,800 s |
| Mathematics | `openai/gpt-5.2` | `openai/gpt-5.2` | high | $4.50 / $2 | 3,600 s |
| CS | `openai/gpt-5.2` | `openai/gpt-5.2` | high | $4.50 / $2 | 3,600 s |

Use native depth 2 and 30 iterations per RLM node, sequential benchmark execution, recursive concurrency 1 and host dispatch concurrency 1. Genuine recursive children retain native root-model selection; default plain helpers and depth-limit fallbacks use native other-backend routing. Explicit allowed model selection follows native behavior. No prompt replacement, compaction, persistence, streaming, speculative execution or orchestrator.

RLM request completion ceiling: 32,768 tokens, including reasoning. Plain baseline: one direct full-task request with the same root model/effort, no RLM system prompt/tools, and 125,000 completion tokens. Seed is 20261210; temperature/top-p are omitted. Provider routing requires OpenAI only, no fallbacks, required-parameter enforcement. Seed support is not a determinism guarantee.

Per run: 64 requests, 1,000,000 total tokens, prompt estimate ceiling 270,000. Financial reservations use a conservative UTF-8 bound capped at 272,000 accepted input tokens, full output exposure, provisional uncached prices and 5% margin. Reasoning tokens are a completion-token subset; zero provider cost is valid. Unknown cost/usage retains reservations and halts further dispatch. Both spent and outstanding reservations count against shared campaign exposure; stricter per-domain ceilings still apply to a shared ledger. Censored/infrastructure failures retain the observed prefix and are not converted to incorrect task scores.

The per-run ceilings above and $18 planned pilot maximum are approved safeguards, not expected expenditures or spending authorization. $85 remains a provisional full-investigation ceiling, subject to review after the pilot. Funding and actual execution authorization will be provided separately in stages. A future live session must use one shared ledger whose ceiling does not exceed separately approved actual spending; prior unknown exposure must remain reserved until reconciled. There is no automatic campaign runner or crash-resume mechanism. The historical `proposed_limits` key is retained in `config.json`; approval status is documented here and clarified in the config warning without altering technical values or opening execution gates.

These are focused observations, not an exact replication of the paper's result tables: five tasks per population, one published Pairs length, these pinned release/evaluator versions, the approved official implementation and prompts, the approved model/routing/token settings and provisional additional host resource limits, Windows isolation and deterministic-only Mathematics evaluation define this experiment. No claim is made that these equal every paper-era model setting, private artifact or evaluation procedure.

## Staged exploratory investigation

The 15 predetermined distinct tasks permit at most 30 paired-condition runs. Each stage extends the same sampled order and retains both RLM and plain conditions.

| Stage | Tasks per domain, cumulative | Runs, cumulative | Sum of configured run ceilings, calculated |
|---|---:|---:|---:|
| 1 | 1 | 6 (3 RLM, 3 plain) | $16.60, within planned $18 pilot safeguard |
| 2 | 3 | 18 | $49.80 |
| 3, if needed | 5 | 30 | $83.00 |

After Stage 1, review operational feasibility, infrastructure censoring and observed resource use. After Stage 2, review whether evidence adequately characterizes meaningful execution-strategy failures before deciding whether Stage 3 is needed. Record continuation/stopping rationale. Never replace, omit or reorder predetermined tasks in response to favourable or unfavourable outcomes. Preserve successful, failed, censored and operationally blocked observations. This is exploratory failure characterization, not a benchmark-wide statistical performance evaluation. No stage is authorized to execute now.

The original LongCoT paper-era sub-model configuration could not be fully established from available sources; using GPT-5.2 for root, helpers and recursive children is an explicit experimental condition. This remains a paper-informed investigation, not an exact reproduction of the [original RLM paper](https://arxiv.org/abs/2512.24601v3).

Published paper costs describe the paper's own configurations, not expected costs for this LongCoT setup. Provider unit prices in `accounting.py` are reservation assumptions checked against the tiny connectivity responses, not a benchmark cost forecast. The stage totals above are arithmetic sums of configured maximum run ceilings. Conservative uncached token bounds and 5% reservation margin are assumptions; no benchmark-scale cost estimate has been verified.

## Host resource limits and non-interference

Additional host-enforced limits remain provisional until pilot-scale behavior is observed. Initial approved conditions remain: 64 requests and 1,000,000 total tokens per run; 270,000-token prompt estimate admission, conservative 272,000-token financial input bound; 32,768 RLM / 125,000 plain completion tokens; Pairs 1,800 s and Mathematics/CS 3,600 s; provider request timeout at most 600 s and never beyond remaining run time; 2 GiB process memory; one Windows process; sequential run/provider dispatch and native recursive concurrency 1. The offline helper's default 30 s timeout is for small fixtures, not the benchmark deadline; future authorized run calls must select the documented domain deadline.

Native RLM depth/iteration termination, helper fallback at the depth limit, reserved-variable handling, restricted LocalREPL builtins and native output/history truncation remain unchanged. Filesystem/network/process/UI restrictions, no inherited handles, sanitized environment, AppContainer capabilities, JSON bounds and isolated evaluator are explicit experimental/security conditions. There is no scratch disk quota. Native execution exceptions may be part of natural RLM behavior under these conditions; host resource stops are recorded separately.

Host financial/request/token/input/deadline stops propagate out of the broker and terminate the restricted worker. No fabricated provider error is delivered, no recovery prompt is injected, and the host does not call native default finalization after interruption. Job memory-limit notifications are consumed by the existing launcher and cause external termination before further model dispatch, rather than allowing a memory-limit failure to become model feedback. Request deadlines also shut down a blocked HTTP socket; live DNS/cancellation/billing semantics remain unverified.

Interrupted runs receive `resource_censored` with a specific reason, available worker trajectory, host dispatch/delivery prefix, token/cost/reservation ledger, elapsed time, and memory limit/peak usage when supplied by the Job notification. Missing provider usage/cost retains reservations and stops dispatch. Naturally completed successes/failures, evaluator-unresolved Mathematics, resource-censored trajectories and operational infrastructure failures remain separate. A censored trajectory shows behavior only up to interruption; it does not establish how the RLM would naturally have completed.

A once-per-run host-only warning is recorded at 50% of the per-run cap using spent plus outstanding reserved exposure. The warning is in the host ledger, never the model's inputs, output or REPL namespace. It can trigger before actual billed spend reaches 50% because reservations are conservative; it does not stop the model.

Before any future live run, full-run admission requires explicit actual spending authorization plus available-credit evidence checked within five minutes (`provider_balance` or `operator_verified_balance`). Verified available credits less outstanding reservations, and authorized remaining budget less spent/reserved exposure, must each cover the entire configured run cap. No partial-cap run is silently admitted. The check never discovers credentials or fetches a balance by itself. All live gates remain closed now.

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

To repeat the offline checks from this worktree with the prepared environment:

```powershell
.\.venv\Scripts\python.exe -I -B -c "import sys; from pathlib import Path; sys.path.insert(0,str(Path.cwd())); from experiments.focused_benchmark.verify import main; raise SystemExit(main())"
```

`acquire.py` is an explicit public-download operation, not part of offline verification. It refuses to overwrite finalized source/sample manifests. Reacquisition belongs in a fresh copy and should be compared against these pins/hashes. `execute_offline_task` provides the small prepared RLM/plain plus independent-evaluation path using scripted outputs and an explicitly shared ledger; synthetic outputs are never benchmark evidence.

## Preservation verification on 2026-12-10

The finalization review passed the full 110-check offline suite (including 44 selected official tests) in 161.74 seconds. Final funding-block and explicit request-timeout recording corrections then passed all 12 focused resource regressions in 21.57 seconds. Ruff check/format and dependency consistency checks passed. These are offline checks with scripted completions, a mocked blocked HTTP socket and actual restricted Windows workers; no new inference or credential access occurred.

The focused tests exercised request-count denial, infinite execution, request timeout and Windows Job memory-limit notification. Each interrupted worker retained its trajectory prefix and precise censoring reason; no recovery/default-finalization provider call followed the host stop. The memory test used a smaller 192 MiB fixture limit to reject a 512 MiB allocation safely; the experimental default remains 2 GiB. Host-only 50% warnings, full-run available-credit/authorized-budget admission and pre-dispatch operational-block records were checked independently.

Local evidence: `.local/verification/cfd55d4a53fa45d7977ba822724f4fb0/` and `.local/finalization-20261210/resource-regressions/`. Source/sample hashes, all original connectivity/revalidation evidence, the baseline tag and historical checkout status were checked during Git preservation. Raw local records remain excluded from Git. The existing root hook was absent; equivalent focused lint/format checks ran explicitly, with exact vendored sources deliberately excluded from reformatting.

## Connectivity evidence preserved

Authentication succeeded through the non-inference key-information endpoint, followed by one small request each to GPT-5, GPT-5-mini and GPT-5.2 via OpenAI. All returned the requested model alias and `CONNECTIVITY_OK`, with `stop` / native `completed`, default service tier and no fallback. Medium/medium/high reasoning effort, seed 20261210 and a 1,024-token completion cap were accepted with required-parameter enforcement. One request per model does not prove effective reasoning effort or seed determinism; benchmark-sized context/completion behavior remains untested.

OpenRouter's public [GPT-5.2 endpoint catalogue](https://openrouter.ai/api/v1/models/openai/gpt-5.2/endpoints) explicitly identifies `OpenAI | openai/gpt-5.2-20251211` under `model_id: openai/gpt-5.2`. [OpenAI documentation](https://developers.openai.com/api/docs/models/gpt-5.2) gives the corresponding dashed snapshot `gpt-5.2-2025-12-11`. The validator now admits only that exact compact-date selected endpoint for GPT-5.2; provider, served-model and other route checks are unchanged. Three recorded responses passed offline revalidation; 34 focused checks passed during that correction.

Provider-reported connectivity cost is $0.00197025. The prior authentication-failed attempt retains its unresolved $0.016128 reservation. Cumulative spent plus held exposure is $0.01809825 against the historical connectivity-only $0.50 cap. The key-information endpoint did not verify account balance; no historical account-balance report is treated as current funding evidence. Connectivity spending does not authorize benchmark spending. No credentials, raw connectivity returns, account metadata or local authorization records belong in Git.

Original failed/accepted responses, ledgers, handoffs, locks, endpoint catalogue capture, all 19 original file hashes and subsequent revalidation remain intact in `.local/connectivity-20261210/`, `.local/connectivity-20261210-retry-1/` and `.local/connectivity-identity-review-20261210/`. These are private local evidence, not source fixtures or publishable experimental results. Historical connectivity handoffs retain the hash of their pre-finalization configuration and durable entry locks; they are not an authorization path for new calls after finalization.

## Remaining limitations and exact steps before a paid run

Live model availability/routing and small-response accounting were verified only by the preserved connectivity calls. Benchmark-scale strategy, latency, context admission, 32,768/125,000 completion ceilings, resource adequacy, interrupted-call billing and remote timeout behavior remain unverified. Reservations are client controls, not a provider-enforced account spending limit. Unknown exposure requires reconciliation. Worker-authored traces are not trusted billing/security records. Restriction probes are evidence of the tested boundary, not proof against every Windows exploit. Mathematical parser/format uncertainty remains explicit; no paid judge or replacement evaluator is introduced.

1. Complete remaining research activities; decide when to resume experimental work.
2. Provide stage funding and separately approve actual benchmark expenditure and the specific first pilot runs. Technical/planned financial approval alone leaves `live_enabled: false` and actual benchmark authorization at $0.
3. Under that later approval, obtain fresh available-credit evidence, reconcile or retain outstanding connectivity exposure, prepare one shared campaign ledger and confirm full-run-cap admission. No credential/balance access or new inference is authorized during preservation.
4. Confirm the initial pilot configuration and create the pilot freeze tag only after funding, execution authorization and pre-run readiness are confirmed. No freeze tag is created now.
5. Run only the separately authorized stage, retain every observation and review the stated continuation criteria before extending it.

Stop point: approved implementation and finalized staged plan preserved for review through the focused branch. All benchmark experiments remain paused; no new connectivity, funding, credential access, pilot freeze or benchmark execution follows from this preservation task.
