"""Save representative controlled mini-POC traces. No live calls or gold inputs."""

import inspect
import json
import platform
from pathlib import Path

from experiments.official_baseline_h2_h5_h6.runners.offline_guard import install

install()  # Before importing RLM: block providers, remote sockets and credential reads.

from experiments.h2_feasibility.common import (  # noqa: E402
    REPO,
    digest,
    git,
    historical_hashes,
    preservation,
    write_json,
)
from experiments.rootcheck_minipoc.scripted import Script, block, execute, finish  # noqa: E402
from experiments.rootcheck_minipoc.tasks import (  # noqa: E402
    deterministic_manifest,
    injected_outcome,
    make_task,
    reconcile,
)
from rlm.rootcheck import RootCheck  # noqa: E402

ROOT = Path(__file__).resolve().parent
PLAIN = "raw = llm_query('Extract current/latest manifest.\\nContext:\\n' + context, outcome='manifest')\nprint(raw)"
SOLVE = (
    "\nimport json\n"
    + inspect.getsource(reconcile)
    + "\nsolution = reconcile(json.loads(raw))\nprint('DEPENDENT_RESULT', solution)"
)


def save_case(
    name, task, programs, outputs, *, child=None, max_depth=2, enabled=True, contracts=None
):
    checker = RootCheck(contracts or [task.contract()], enabled=enabled)
    result, requests, trajectory = execute(
        task, Script(programs, outputs, child), checker, max_depth=max_depth
    )
    snapshot = checker.snapshot()
    path = ROOT / "results" / (name + ".json")
    write_json(
        path,
        {
            "condition": "controlled scripted execution; labelled faults; no live models",
            "name": name,
            "source_format": task.format,
            "original_source": task.document,
            "response": result.response,
            "model_requests": requests,
            "trajectory": trajectory,
            "ledger": snapshot,
        },
    )
    return {
        "name": name,
        "artifact": path.relative_to(ROOT).as_posix(),
        "response": result.response,
        "scripted_requests": len(requests),
        "verdicts": [r["verdict"] for r in snapshot["actions"]],
        "feedback": [r["feedback_status"] for r in snapshot["actions"]],
        "nodes": len(snapshot["nodes"]),
    }


def run() -> None:
    before = historical_hashes()
    literature = REPO / "research/rootcheck/FOCUSED_H2_H5_NOVELTY_VERIFICATION.md"
    literature_hash = digest(literature.read_bytes())
    rows = []
    task = make_task(12, seed=11)
    valid = injected_outcome(task, "valid")
    bad = injected_outcome(task, "altered")
    repair = "raw = llm_query('Repair current/latest manifest.\\nContext:\\n' + context, outcome='manifest', replaces='run-1/action-1')\nprint(raw)"
    programs = [block(PLAIN + SOLVE), block(repair + SOLVE), block(finish("json.dumps(solution)"))]
    rows.append(save_case("plain-repair", task, programs, [bad, valid]))
    rows.append(save_case("baseline-matched-repair", task, programs, [bad, valid], enabled=False))
    assert (
        rows[-1]["response"]
        == rows[-2]["response"]
        == json.dumps(reconcile(deterministic_manifest(task)))
    )
    child_programs = [
        block("print('CHILD_INSPECT', len(context))"),
        block(finish(repr(bad))),
        block("print('CHILD_INSPECT', len(context))"),
        block(finish(repr(valid))),
    ]
    root_programs = [
        block(
            "raw = rlm_query('CHILD_TASK current/latest extraction', context, outcome='manifest')\nprint(raw)"
            + SOLVE
        ),
        block(
            "raw = rlm_query('CHILD_TASK corrected extraction', context, outcome='manifest', replaces='run-1/action-1')\nprint(raw)"
            + SOLVE
        ),
        block(finish("json.dumps(solution)")),
    ]
    rows.append(save_case("child-return-repair", task, root_programs, [], child=child_programs))
    assert rows[-1]["nodes"] == 3 and rows[-1]["verdicts"] == ["mismatch", "supported"]
    reuse = "declare_outcome('manifest', 'reused', inputs=context)\nreused = raw\nprint('EXPLICIT_REUSE_OF_INVALID_RAW')"
    rows.append(
        save_case(
            "invalid-reuse", task, [block(PLAIN + SOLVE), block(reuse), block(finish())], [bad]
        )
    )
    assert rows[-1]["verdicts"] == ["mismatch", "mismatch"]
    payload = deterministic_manifest(task)
    payload["total"] = sum(r["value"] for r in payload["records"].values()) + 1
    rows.append(
        save_case(
            "direct-final-before-feedback",
            task,
            [
                block(
                    "declare_outcome('manifest_total', 'out', inputs=context)\nout = "
                    + repr(payload)
                    + "\n"
                    + finish()
                )
            ],
            [],
            contracts=[task.contract(total=True)],
        )
    )
    assert rows[-1]["feedback"] == ["not_delivered_loop_closed"]
    fresh = make_task(64, seed=109, format="mixed")
    rows.append(
        save_case(
            "fresh-mixed-64-supported",
            fresh,
            [block(PLAIN + SOLVE), block(finish("json.dumps(solution)"))],
            [injected_outcome(fresh, "valid")],
        )
    )
    assert rows[-1]["verdicts"] == ["supported"]
    ambiguous = make_task(24, seed=109, format="mixed", ambiguous=True)
    candidate = injected_outcome(make_task(24, seed=109, format="mixed"), "valid")
    rows.append(
        save_case("fresh-ambiguous-24", ambiguous, [block(PLAIN), block(finish())], [candidate])
    )
    assert rows[-1]["verdicts"] == ["unresolved"]
    assert digest(literature.read_bytes()) == literature_hash
    source_paths = ["rlm/core/rlm.py", "rlm/environments/local_repl.py"] + [
        p.relative_to(REPO).as_posix() for p in (REPO / "rlm/rootcheck").glob("*.py")
    ]
    summary = {
        "study": "H2 mini-POC development verification",
        "client_date": "2026-12-06",
        "python": platform.python_version(),
        "development_base": git("rev-parse", "HEAD"),
        "frozen_reference": "e11f1a8f8ee4490686e16dd6463233abe08a07eb",
        "runtime_sha256": {p: digest((REPO / p).read_bytes()) for p in source_paths},
        "live_requests": 0,
        "cases": rows,
        "historical_preservation": preservation(before),
        "literature_sha256_unchanged": literature_hash,
        "comparison": "Matched scripted repair succeeds with RootCheck enabled and disabled. The parser solves supported tasks without a model. These are compatibility/conformance results, not autonomous repair effectiveness or generalization evidence.",
        "limits": "Advisory checks; explicit outcomes only; CP3 after consumption; no H5 gate. Ambiguous latest source/unsupported semantics remain unresolved. Natural execution and held-out effectiveness evaluation remain future work.",
    }
    write_json(ROOT / "results/summary.json", summary)
    print(
        json.dumps(
            {
                "cases": len(rows),
                "checks": "passed",
                "live_requests": 0,
                "artifacts": str(ROOT / "results/summary.json"),
            }
        )
    )


if __name__ == "__main__":
    run()
