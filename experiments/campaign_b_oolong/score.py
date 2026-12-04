"""Researcher-only numeric scoring; raw answer and parser status stay visible."""

import ast
import json
import re
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def published_score(task_id: str, actual_return: str) -> dict:
    """Execute only the two pinned pure numeric scorer functions, no SDK imports."""
    source = (ROOT / "researcher/upstream_eval.py").read_text(encoding="utf-8")
    names = {"synth_attempt_answer_parse", "synth_process_response"}
    tree = ast.parse(source)
    functions = [
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names
    ]
    if {node.name for node in functions} != names:
        raise ValueError("Pinned scorer structure changed")
    namespace = {"ast": ast}
    exec(
        compile(ast.Module(body=functions, type_ignores=[]), "pinned_numeric_scorer", "exec"),
        namespace,
    )
    row = json.loads((ROOT / "researcher" / (task_id + ".source.json")).read_text(encoding="utf-8"))
    if row["answer_type"] != "ANSWER_TYPE.NUMERIC":
        raise ValueError("This adapter supports only the selected numeric tasks")
    return namespace["synth_process_response"](row, actual_return, "actual-return-extraction")


def score(task_id: str, actual_return: str) -> dict:
    gold = json.loads((ROOT / "researcher" / (task_id + ".oracle.json")).read_text())[
        "released_answer"
    ]
    matches = list(re.finditer(r"(?im)^\s*Answer:\s*([+-]?\d+)\s*[.]?\s*$", actual_return))
    bare = re.fullmatch(r"\s*([+-]?\d+)\s*", actual_return)
    values = [int(m[1]) for m in matches] or ([int(bare[1])] if bare else [])
    parsed = values[0] if len(values) == 1 else None
    return {
        "task_id": task_id,
        "raw_actual_return": actual_return,
        "gold": gold,
        "parsed_integer": parsed,
        "parser_status": "unambiguous"
        if parsed is not None
        else "ambiguous"
        if values
        else "unparsed",
        "exact_correct": parsed == gold,
        "answer_format_satisfied": len(matches) == 1,
        "numeric_distance_score": str(Decimal("0.75") ** abs(gold - parsed))
        if parsed is not None
        else None,
        "published_parser_result": published_score(task_id, actual_return),
        "hypothesis_classification": "Requires evidence review; correctness alone is insufficient",
    }
