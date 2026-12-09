# RootCheck H2 mini-POC

This opt-in development mechanism validates explicitly declared extraction outcomes
inside the official RLM execution loop. It is a bounded source-conformance prototype,
not the finalized contribution, a semantic verifier or a final-answer gate.

## Configure

```python
from rlm import RLM
from rlm.rootcheck import OutcomeContract, RootCheck

contract = OutcomeContract.extraction(
    "manifest",
    requirement="Reconcile shipments using current sources and highest revision.",
    subgoal="Extract all current/latest quantities with their exact source IDs.",
    source_payload=document,  # Original text supplied to the action, not gold answers.
    source_records=normalized_source_records,
)
checker = RootCheck([contract])
rlm = RLM(
    backend="openai", backend_kwargs={"model_name": "your-model"},
    rootcheck=checker, max_concurrent_subcalls=1,
)
```

The trusted source adapter supplies records with `key`, `scope`, integer `revision`,
`qty` and `source_id`. Result JSON must be `{"records": {key: {"qty": int,
"source_id": str}}}`. `fields` and `value_field` support other exact integer/string
fields. The unique highest revision within the declared scope wins. Tied latest
sources remain ambiguous. The original source and its normalized representation are
both retained; adapter correctness is an explicit trust assumption.

Researcher/task-authored contracts distinguish original requirements from issued
subgoals. They must exist before execution. No automatic obligation generation occurs.
Enabled model prompts advertise the registered contracts and declaration API.

Generated Python can use:

```python
raw = llm_query(instruction + "\nContext:\n" + context, outcome="manifest")
raw_child = rlm_query(instruction, context, outcome="manifest")
# After feedback identifies an earlier action, explicitly revalidate a replacement:
fixed = llm_query(repair_prompt, outcome="manifest", replaces="run-1/action-1")

declare_outcome("manifest", "new_result", inputs=context)
new_result = produce_result()  # A new variable assigned in this block.
```

`inputs` is declared evidence for direct Python; it does not prove that arbitrary code
used those inputs faithfully. Untagged delegations are outside validation coverage.
Structured plain-call sources use the explicit `\nContext:\n` materialization convention.
Omitted/different source materialization leaves source-based judgments unresolved.

## Checkpoints and evidence

| Boundary | Behavior |
| --- | --- |
| CP1 | Freeze the selected host contract, source scope and actual supplied inputs before dispatch/declaration. |
| CP2 | Inspect raw helper/child returns before returning them to parent Python. Retain duplicates before JSON overwrite. |
| CP3 | Validate explicitly declared Python result variables after block execution, including execution-error/missing-result status. |
| CP5 | Add bounded feedback to the next actual model-client request, independently of stdout truncation. Retain delivered feedback in that node's history. |

`checker.snapshot()` returns a copy of the host-maintained ledger: node/action/result
IDs, parent/child links, immutable JSON source/contract/input/result snapshots and
hashes, per-obligation `supported`/`mismatch`/`unresolved` findings, delivery attempts
and replacement references. Old mismatches remain intact. A different source or
contract requires new validation; an old support verdict is not transferred.

Optional `total_field` checks internal arithmetic consistency, which does not prove
field fidelity. A declared semantic requirement without a predicate stays unresolved.
Feedback identifies failed obligations, source values/references and verification or
replacement options. Delivery means the model client returned after receiving the
message, not that the model understood or acted on it. Failed dispatch and loop closure
before delivery are recorded distinctly. No retries are created by RootCheck.
The helper `error_text` status uses the runtime's `Error:` prefix; Python error status
uses captured stderr. These are observable signals, not typed failure provenance.

## Limits and H5 interface

The policy is advisory: the original raw return proceeds. Detection before consumption
does not imply containment. Python can consume/reuse invalid data, catch errors and
retain mutations. Explicit revalidation can detect reuse; general dependency or use
tracking is absent. CP3 cannot prevent earlier consumption within its block.

Same-block finals still proceed, with pending feedback marked
`not_delivered_loop_closed`. Default-answer model calls can receive pending findings.
This does not implement H5 acceptance enforcement. Future H5 work must bind actual
selected final dependencies to the exact checked result/source/contract versions and
consider unresolved child evidence; a supported parent extraction is not a blanket
endorsement of all child obligations or the final answer.

Enabled scope is sequential, nonpersistent, nonspeculative LocalREPL. Other environments,
batch calls and concurrent children are rejected. `rootcheck=None` (default) and
`RootCheck(..., enabled=False)` retain the ordinary model prompt/feedback path.
No new core dependencies, LLM judges, database or general evidence graph are used.

## Offline verification

```powershell
.venv\Scripts\python.exe -B -m pytest tests/test_rootcheck.py -q -p no:cacheprovider
.venv\Scripts\python.exe -B -m experiments.rootcheck_minipoc.run_offline
```

The runner blocks provider imports, remote sockets and credential reads before
importing RLM. It writes representative actual scripted requests, Python execution
outputs and ledgers under `experiments/rootcheck_minipoc/results/`.

The suite uses 8–64 shipments, four related sources per shipment, archived records,
amendments and JSONL/TSV/mixed formats. Controlled faults cover omissions, duplicate
keys, schema-valid value corruption, wrong scope/superseded sources, non-delivery,
execution errors and ambiguity. It includes child-local and parent recovery,
old-result revalidation, unsupported semantics, feedback dispatch/closure and disabled
equivalence. Fresh development instances are not claimed as held-out evaluation.

Matched scripted recovery remains possible with checks enabled or disabled; this
does not demonstrate autonomous recovery improvement. A deterministic parser/solver
is included as a substantive comparison and already solves this bounded task family
without a model. Natural strategy selection and comparative effectiveness require
future separately authorized evaluation. No live calls are made by these tests.

## Bounded live verification preparation

The preserved starting implementation is commit
`8a9c7a3895c78df30b58d3f028faa1bb87615383`. Preparation adds a separate live path;
the existing offline runner, scripted experiments and saved mini-POC traces stay intact.
No live requests are authorized by preparation.

Readiness changes are limited to complete contract/schema communication, coverage
notes for untagged/unsupported calls, clearer invalid-contract/replacement errors,
nonfatal capture of unsupported Python results, and bounded feedback summaries.
Unsupported result snapshots contain a type descriptor, not the raw value: their hash
is explicitly a descriptor hash. Full findings stay in the ledger when feedback is
summarized. Pending findings may still be undelivered when execution ends. Successful
client return acknowledges delivery; broker dispatch and provider response are separate
events. Neither establishes that a model used feedback or independently recovered.

`live_protocol.py` contains the complete user task, clean sequential system prompt,
models and limits. `run_live.py` handles preparation, the existing host broker and
host-only evaluation. `live_worker.py` is appended to the reused mailbox BaseLM
transport; it invokes the actual RLM loop, not a scripted model. `verify_live.py`
uses canned responses solely to verify deployment and admission offline.

The proposed task has 12 shipments, seed 211, JSONL sources, current/archive records
and stock amendments. Eligibility is request > 0, sufficient stock, quality=1 and
hold=0. Rank by request descending, then ID ascending; return up to three IDs and
their requested-quantity total. Exact model-facing initial requests and complete
contract instructions are saved in `experiments/rootcheck_minipoc/live/plan.json`.
Contracts communicate requirements, schemas and source rules, without source answer
values, reference solutions or expected verdicts in those instructions.

| Scenario | Purpose and admission condition |
| --- | --- |
| A | Independent strategy selection, including legitimate direct Python. No injected faults. |
| A-control | Same initial messages, synthetic source, model and sequential tools; validation disabled. This is a protocol-matched control, not the ordinary RLM prompt baseline. |
| B | Only if A lacks plain-helper coverage: request relevant `llm_query()` extraction. |
| C | Only if earlier enabled runs lack iterative-child coverage: request `rlm_query()`, child Python inspection and a subsequent child turn. |

There is no automatic scenario progression or repetition. The active manual plan
admits **A only**: A-control/B/C are selectable CLI names but require separate
authorization and preparation. Failure, incomplete
cleanup or uncertain billing stops further runs. A controlled live recovery scenario
is excluded and would need a separately approved plan. Faults in readiness sentinels
are synthetic transport fixtures, never faults injected into these live scenarios.

The root uses `openai/gpt-5`; plain helpers, genuine children and depth-limit fallback
use `openai/gpt-5-mini`, through OpenRouter, OpenAI-only routing, medium reasoning,
no provider fallback or retries. `live_worker.delegation_routing()` supplies mini when
generated Python omits a delegation model, and refuses conflicting overrides. This
experiment-only wrapper prevents genuine children inheriting GPT-5; `other_backends`
alone does not configure genuine-child selection. The original RLM and RootCheck
validation implementation are unchanged by this routing revision.
Proposed price ceilings per million input/output tokens are $1.25/$10 for GPT-5 and
$0.25/$2 for mini, carried from E3; current prices and balance have NOT
been queried during preparation. Authorization execution rechecks prices and account
balance and stops on changes. The host reuses `Ledger`, `Broker`, `OpenRouterHTTP`,
the existing conservative input bound and strict routing/usage reconciliation.

Current authorization limits: one Scenario A trajectory, eight requests total, four iterations
per RLM instance, max_depth=2 (root depth 0, genuine child depth 1), 48,000 conservative
input tokens and 8,192 completion tokens per request, 128 KiB payload/response, 120 s
per HTTP request, 600 s dispatch window, $1 aggregate. Every
request, including descendants/fallback/default answers, needs a durable conservative
reservation before dispatch. Four root iterations plus its default completion allow
at most five GPT-5 requests; the remaining requests within the shared eight-request
ceiling use mini. At maximum token bounds, the 10% margin reserves $0.156112 per GPT-5
request and $0.0312224 per mini request. The routing-aware upper bound is $0.8742272
for the one trajectory, below its $1 run and aggregate caps.
An unconstrained all-GPT-5 eight-request envelope would be $1.248896 per trajectory;
this is not an admissible schedule under $1. The independent ledger rejects such
unexpected exposure before dispatch rather than weakening the ceiling.
Unknown billing holds its reservation and stops
progression. No further requests are dispatched after the deadline; bounded draining
and cleanup can finish later. Up to three metadata GETs per attempted scenario are
separate from completion requests, with 30 s connection timeouts.

Each trajectory uses a fresh checker/REPL state in the existing Windows
AppContainer/Job boundary. Only a minimal runtime/transport payload is staged; the
task generator, deterministic solver, evaluator, unrelated research, credentials and
archived fixture programs are excluded. Credentials remain in the host. Private
worker scratch and profiles are cleaned up. This is isolation from host files/network,
not a claim that an adversarial model cannot manipulate its own Python observations.

Evidence includes complete broker requests/responses, provider route/usage/cost,
generated Python, REPL output, distinct environment identities, child iterations,
ledger snapshots, exact feedback and final return. `evaluate()` runs only on the
host, using the independent parser/solver. It indexes validation opportunities,
mismatches, unresolved/pending outcomes, feedback and replacements separately from
final correctness. Child coverage requires separate child execution and subsequent
model-facing execution feedback; semantic use, recovery causality and propagation
still require reviewing the recorded code and messages. No declared outcome means
no observed H2 validation opportunity. Untagged calls remain outside validation.

Source contracts still cover the whole original source. Slicing/reformatting does
not gain artificial support: source-based findings remain unresolved when binding
cannot be established. There is no general chunk validator or dependency tracking.
The task remains deterministically solvable and does not prove a need for recursion
or comparative research effectiveness.

Preparation commands (no provider calls; Windows deployment needs permission to
create temporary AppContainer profiles):

```powershell
.venv\Scripts\python.exe -B -m experiments.rootcheck_minipoc.run_live --prepare
.venv\Scripts\python.exe -B -m experiments.rootcheck_minipoc.run_live --verify-offline
.venv\Scripts\python.exe -B -m pytest tests/test_rootcheck_live_readiness.py tests/test_rootcheck.py tests/test_rlm_query.py tests/test_local_repl.py tests/test_subcall.py tests/test_local_execution.py tests/test_parsing.py -q -p no:cacheprovider
```

For the user to initiate manually from the repository root, use the exact SHA256
of the newly reviewed `live/plan.json`. One command executes one scenario:

```powershell
.venv\Scripts\python.exe -u -X utf8 -B -m experiments.rootcheck_minipoc.run_live --execute-authorized A --authorization-plan-sha256 REVIEWED_PLAN_SHA256
$LASTEXITCODE
```

Do not substitute A-control, B or C under this A-only plan. The flag is an operator assertion, not authorization by
itself. Identity changes invalidate readiness. Durable state/locks refuse replay.
Live execution is disabled by default. Preparation does not implement H5 or modify
the original offline mini-POC evidence.

Manual terminal/evidence capture uses `live_observe.RunObservation`: the existing
broker polls the worker's flushed event file during execution. Passive wrappers in
`live_worker.rootcheck_observation()` expose CP1/CP2/CP3, queued feedback, CP5
dispatch and returned-client acknowledgement. They do not change prompts, findings
or recovery. Returned-client acknowledgement does not establish understanding.
The display shows actual returned text/Python and REPL stdout/stderr, never private
reasoning. Raw inputs, full bindings and snapshots remain in structured evidence.

Every invocation gets an exclusive `live/results/A-<UTC timestamp>-<suffix>/`
directory containing `terminal-output.txt`, flushed `trace.jsonl`, `trace.json`,
`trace.pretty.json`, `ledger.json` and `summary.json`. Offline checks use an
`OFFLINE-` prefix. Both JSON exports contain identical information and array order.
Host arrival order and worker sequence numbers are distinct; cross-process clocks
are not treated as a globally synchronized execution timeline. Original broker
JSON/journals/events remain under `live/results/broker/`, with linked run IDs.
The host-only evaluator is separate from model-visible inputs. A correct answer
alone is not evidence of autonomous recovery or validation effectiveness.

The UTF-8 tee writes and flushes host stdout/stderr to the terminal and transcript
as events arrive, including preflight failures. ANSI/control escapes are shown
literally for plain text; this is not a byte-exact screen or PowerShell prompt
capture. REPL output is available after each block, and model text after each
response (no token streaming). Worker exceptions are surfaced from their response
record; unrelated native subprocess console output is not captured. Exit status is
0 for completed execution, 1 for failure/censoring and 130 for cancellation. Final
answer correctness is reported independently. Ctrl+C retains partial structured
exports and text. Force-kill/power loss may leave only the flushed transcript,
JSONL/journal prefixes and initial JSON snapshots; final exports cannot be guaranteed.
No retry follows any interruption, uncertain billing or failed operational attempt.

### Separate A-control preparation after completed A

`run_live --prepare-control` performs offline preparation only. It checks the
completed A run, copies its exact dataset/task/models/limits, compares initial
messages with A's actual first provider request, and reuses the verified isolated
worker with one canned control deployment. It never calls provider/account APIs.
The new plan and readiness record live under `live/authorizations/A-control/`;
the completed A plan, outputs, broker records, state and locks are preserved.
The control has its own one-trajectory state/lock and independent $1 maximum.

Manual execution uses `--execute-authorized A-control --authorization-plan-sha256
REVIEWED_CONTROL_SHA256`; the runner selects the separate control plan/state.
A, B and C cannot use that authorization. Current prices and available balance
are checked by the manual runner before any completion request, as for A.

This is a protocol-matched control: identical initial task/schema/contract guidance
and tool signatures are retained. `declare_outcome` is a no-op; helpers accept
outcome/replaces keywords without binding or validating them. There are no
RootCheck findings, coverage notices or CP5 feedback messages. Ordinary REPL
errors/results, passive traces, resource admission and the independent host
evaluator remain active. Subsequent model outputs and paths may differ naturally;
recursive delegation is not required. It is not an unmodified-prompt RLM baseline,
and a single stochastic pair cannot establish causal effectiveness.
