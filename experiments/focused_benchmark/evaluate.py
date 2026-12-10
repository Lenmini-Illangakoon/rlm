"""Independent pinned scoring. Never supplies evaluator truth to RLM workers."""

import ast
import re
from types import SimpleNamespace

from .common import LOCAL, ROOT, read_json, sha
from .vendor.longcot._types import MathVerifyOptions, Question
from .vendor.longcot._verify import _cs, _math


def check_vendor() -> None:
    for record in read_json(ROOT / "sources.json")["records"]:
        if record.get("path", "").startswith("vendor/"):
            assert sha((ROOT / record["path"]).read_bytes()) == record["sha256"]


def check_data() -> None:
    for relative, expected in read_json(ROOT / "sources.json")["generated_artifacts"].items():
        if sha((ROOT / relative).read_bytes()) != expected:
            raise ValueError("Acquired benchmark input or gold changed: " + relative)


def pair_score(gold, output: str) -> dict:
    source = (ROOT / "vendor/pairs_source.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    nodes = [
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef)
        and n.name in {"score", "_parse"}
        or isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "COMPARISON_PHRASES" for t in n.targets)
    ]
    namespace = {"ast": ast, "re": re, "Task": SimpleNamespace}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "pinned_pairs_scorer", "exec"), namespace)
    score = namespace["score"](
        SimpleNamespace(dataset="oolong_pairs_32768", answer=repr(gold)), output
    )
    return {
        "metric": "set_f1",
        "score": score,
        "status": "scored",
        "raw_return": output,
        "parsed_pairs": len(set(re.findall(r"\((\d+),\s*(\d+)\)", output))),
    }


def score_row(domain: str, row: dict, output: str) -> dict:
    if domain == "pairs":
        return pair_score(row["answer"], output)
    question = Question(
        question_id=row["id"],
        domain=domain,
        difficulty="easy",
        prompt=row["prompt"],
        problem=row["problem"],
        answer=row["answer"],
    )
    if domain == "math":
        # Preserve the author's intermediate distinction instead of allowing the
        # fallback-disabled bool API to conflate unresolved equivalence with wrong.
        expected = _math._answer_components(question.answer)
        predicted = _math._extract_predicted_math_components(output)
        if expected is None:
            raise ValueError("Missing canonical mathematical answer")
        status = (
            "unresolved" if predicted is None else _math._compare_components(expected, predicted)
        )
        verdict = {
            "match": "correct",
            "mismatch": "incorrect",
            "unresolved": "unresolved",
            "textual": "unresolved",
        }[status]
        official = _math.verify_math(output, question, MathVerifyOptions(enable_fallback=False))
        return {
            "status": verdict,
            "score": 1 if verdict == "correct" else 0 if verdict == "incorrect" else None,
            "official_deterministic_bool": official,
            "comparison_status": status,
            "raw_return": output,
            "paid_fallback_enabled": False,
        }
    functions = {
        "HM": _cs.verify_json,
        "MFMC": _cs.verify_json,
        "Scheduling": _cs.verify_json,
        "TM": _cs.verify_json,
        "MCM": _cs.verify_json,
        "LLVM": _cs.verify_json,
        "Backprop": _cs.verify_cs_int_list,
        "DistMem": _cs.verify_cs_int_list,
        "VLIW": _cs.verify_cs_integer,
        "CodeTrace": _cs.verify_cs_integer,
    }
    correct = functions[row["template"]](output, question)
    return {
        "status": "correct" if correct else "incorrect",
        "score": int(correct),
        "raw_return": output,
        "answer_format_present": bool(re.search(r"solution\s*=", output)),
    }


def evaluate(domain: str, task_id: str, output: str) -> dict:
    """Evaluate untrusted generated text only in a separate restricted process."""
    from .isolation import build_stage, close_stage, launch, prepare_work

    check_vendor()
    check_data()
    row = next(q for q in read_json(LOCAL / f"gold/{domain}.json") if q["id"] == task_id)
    stage = build_stage(evaluator=True)
    try:
        response = launch(
            prepare_work(stage),
            {"operation": "evaluate", "cases": [{"domain": domain, "task": row, "output": output}]},
            timeout=30,
        )
        if response["response"] is None or not response["response"]["ok"]:
            raise RuntimeError("Independent evaluator failed; no correctness verdict")
        return {"domain": domain, "task_id": task_id, **response["response"]["result"][0]}
    finally:
        close_stage(stage)
