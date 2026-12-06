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
