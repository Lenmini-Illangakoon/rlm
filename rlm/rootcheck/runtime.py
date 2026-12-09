"""Small host-maintained, per-trajectory evidence and feedback mechanism."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from rlm.rootcheck.validation import OutcomeContract, fingerprint, freeze, validate


class RootCheck:
    """Optional H2 adapter. It observes/validates returns; it does not block them.

    Contracts are registered by the host, not authored by executed model code.
    Source/result/contract snapshots are immutable JSON strings internally. Public
    snapshots are copies. Sequential LocalREPL only; no adversarial trust guarantee.
    """

    def __init__(
        self, contracts: list[OutcomeContract], *, enabled: bool = True, feedback_limit: int = 6000
    ):
        if feedback_limit < 1000:
            raise ValueError("Feedback limit must be at least 1000 characters")
        if len({c.name for c in contracts}) != len(contracts):
            raise ValueError("Contract names must be unique")
        self.enabled = enabled
        self.feedback_limit = feedback_limit
        self._contracts = {c.name: c.specification for c in contracts}
        self._records: dict[str, dict] = {}
        self._nodes: list[dict] = []
        self._coverage: list[dict] = []
        self._run_count = 0
        self._node: ContextVar[str | None] = ContextVar("rootcheck_node", default=None)
        self._parent_action: ContextVar[str | None] = ContextVar(
            "rootcheck_parent_action", default=None
        )

    def snapshot(self) -> dict:
        result = {"nodes": self._nodes, "actions": list(self._records.values())}
        if self._coverage:
            result["coverage"] = self._coverage
        return json.loads(freeze(result))

    def coverage(self, kind: str, **details) -> None:
        """Record unsupported/undeclared activity without inventing obligations."""
        self._coverage.append({"node": self._node.get(), "kind": kind, **details})

    def instructions(self) -> str:
        contracts = []
        for name, specification in self._contracts.items():
            spec = json.loads(specification)
            structure = {"records": {"<source key>": spec["fields"]}}
            if spec["total_field"]:
                structure[spec["total_field"]] = "int: sum of returned record values"
            contracts.append(
                {
                    "name": name,
                    "requirement": spec["requirement"],
                    "subgoal": spec["subgoal"],
                    "result_structure": structure,
                    "scope": spec["scope"],
                    "version_rule": spec["version_rule"],
                }
            )
        return (
            "RootCheck H2 protocol for explicitly declared outcomes. Registered task-authored contracts: "
            + freeze(contracts)
            + ". result_structure is a type specification, not literal values: replace <source key> "
            "with each exact source key; int/str mean values of those types. "
            + ". Use llm_query(prompt, outcome='contract_name') or "
            "rlm_query(instruction, context, outcome='contract_name') for a matching subgoal. "
            "Return exactly the specified fields and types (int excludes bool), without prose or duplicate keys. "
            "These contracts cover the WHOLE original source in context, not chunks/subsets. Plain helpers must "
            "receive the entire unchanged source text in their prompt; structured sources must be serialized "
            "as JSON after a final newline-Context-colon-newline delimiter (\\nContext:\\n). Recursive calls "
            "must receive the unchanged original context. Reformatted/subset sources cannot establish this "
            "binding: source-related judgments remain unresolved, not evidence of an incorrect partial extraction. "
            "Retain raw helper strings before parsing so duplicate keys remain observable. For a direct Python result, "
            "call declare_outcome('contract_name', 'new_variable', inputs=source_payload) before assigning "
            "that new variable in the same block; declare a JSON object/string, not a DataFrame/set/generator. "
            "Forward the required structure to plain helpers, which do not inherit these instructions. "
            "Corrected calls/declarations may supply replaces='action_id' using an earlier completed action in "
            "this same node; keep the source unchanged when using the same contract. "
            "Validation is advisory: read feedback, verify cited evidence, and preserve unresolved obligations. "
            "Passing these checks does not establish whole-task correctness or authorize final completion. "
            "Only sequential single-call LocalREPL execution is supported."
        )

    @contextmanager
    def node(self, depth: int, task: Any, instruction: str | None) -> Iterator[None]:
        parent = self._node.get()
        if parent is None:
            self._run_count += 1
        node_id = f"run-{self._run_count}/node-{len(self._nodes) + 1}"
        row = {
            "id": node_id,
            "parent": parent,
            "parent_action": self._parent_action.get(),
            "depth": depth,
            "task_json": freeze(task),
            "instruction": instruction,
            "status": "running",
        }
        self._nodes.append(row)
        token = self._node.set(node_id)
        try:
            yield
        except BaseException:
            row["status"] = "raised"
            raise
        else:
            row["status"] = "returned"
        finally:
            for record in self._records.values():
                if record["node"] == node_id and record["feedback_status"] == "pending":
                    record["feedback_status"] = "not_delivered_loop_closed"
            self._node.reset(token)

    @contextmanager
    def delegation(self, action: str) -> Iterator[None]:
        token = self._parent_action.set(action)
        try:
            yield
        finally:
            self._parent_action.reset(token)

    def begin(self, contract: str, route: str, inputs: dict, *, replaces: str | None = None) -> str:
        if self._node.get() is None:
            raise RuntimeError("RootCheck action requires an active RLM trajectory")
        if not isinstance(contract, str) or contract not in self._contracts:
            self.coverage("unknown_contract", identifier_type=type(contract).__name__)
            raise ValueError(
                f"Unknown outcome contract; available identifiers: {list(self._contracts)}"
            )
        specification = self._contracts[contract]
        if replaces is not None:
            prior = self._records.get(replaces) if isinstance(replaces, str) else None
            if prior is None or prior["node"] != self._node.get() or "result_json" not in prior:
                self.coverage("invalid_replacement_reference")
                raise ValueError(
                    "replaces must identify a completed earlier outcome in this same RLM node"
                )
        spec = json.loads(specification)
        action = f"run-{self._run_count}/action-{len(self._records) + 1}"
        actual = json.loads(freeze(inputs))
        source = spec["source_payload"]
        if route == "plain":
            prompt = actual["prompt"]
            if isinstance(source, str):
                bound = source in prompt
            else:
                # Explicit materialization convention for structured plain-call inputs.
                suffix = prompt.partition("\nContext:\n")[2]
                try:
                    bound = freeze(json.loads(suffix)) == freeze(source)
                except ValueError:
                    bound = False
        else:
            bound = freeze(actual["context"]) == freeze(source)
        self._records[action] = {
            "id": action,
            "result_id": action + "/result",
            "node": self._node.get(),
            "route": route,
            "contract": contract,
            "contract_json": specification,
            "contract_hash": fingerprint(spec),
            "source_hash": fingerprint(
                {"payload": source, "records": spec["source_records"], "scope": spec["scope"]}
            ),
            "input_json": freeze(actual),
            "input_hash": fingerprint(actual),
            "source_bound": bound,
            "replacement_of": replaces,
            "replaced_by": [],
            "execution_status": "pending",
            "feedback_status": "pending",
            "delivery_attempts": [],
            "checks": [],
        }
        return action

    def complete(self, action: str, raw: Any, *, execution_status: str = "returned") -> None:
        record = self._records[action]
        if record["execution_status"] != "pending":
            raise ValueError("An outcome cannot overwrite existing evidence")
        try:
            record["result_json"] = freeze(raw)
        except (TypeError, ValueError, RecursionError):
            record["result_json"] = freeze(
                {"unobserved": "unsupported JSON result", "python_type": type(raw).__name__}
            )
            record["result_capture"] = "unsupported"
        else:
            record["result_capture"] = "exact_json"
        record["result_hash"] = fingerprint(json.loads(record["result_json"]))
        record["result_hash_kind"] = (
            "captured_json"
            if record["result_capture"] == "exact_json"
            else "capture_descriptor_only"
        )
        record["execution_status"] = execution_status
        record["child_nodes"] = [n["id"] for n in self._nodes if n["parent_action"] == action]
        spec = json.loads(record["contract_json"])
        record["checks"] = (
            [
                {
                    "obligation": "outcome",
                    "verdict": "unresolved",
                    "expected": "A declared outcome is produced for validation.",
                    "evidence": execution_status,
                }
            ]
            if raw is None and execution_status != "returned"
            else validate(spec, raw, source_bound=record["source_bound"])
        )
        if record["result_capture"] == "unsupported":
            self.coverage("unsupported_result_type", action=action, python_type=type(raw).__name__)
            record["checks"] = validate(
                spec, "Unavailable JSON", source_bound=record["source_bound"]
            )
            for check in record["checks"]:
                check.update(
                    verdict="unresolved",
                    evidence="Cannot capture this Python value as strict JSON; return a JSON object/string.",
                )
        if not record["source_bound"]:
            record["checks"].append(
                {
                    "obligation": "source_binding",
                    "verdict": "unresolved",
                    "expected": "The actual supplied source matches the registered source payload.",
                    "evidence": "Source payload differs or is not exactly materialized; source-based support is unresolved.",
                }
            )
        if execution_status != "returned":
            record["checks"].append(
                {
                    "obligation": "execution",
                    "verdict": "unresolved",
                    "expected": "A normally returned outcome is available.",
                    "evidence": execution_status,
                }
            )
        verdicts = {check["verdict"] for check in record["checks"]}
        record["verdict"] = (
            "mismatch"
            if "mismatch" in verdicts
            else "unresolved"
            if "unresolved" in verdicts
            else "supported"
        )
        record["unresolved"] = [
            c["obligation"] for c in record["checks"] if c["verdict"] == "unresolved"
        ]
        prior_id = record["replacement_of"]
        if prior_id is not None:
            prior = self._records[prior_id]
            prior["replaced_by"].append(action)
            record["same_support_binding"] = (
                prior["contract_hash"] == record["contract_hash"]
                and prior["source_hash"] == record["source_hash"]
            )
        record["feedback"] = self.feedback_text(record)

    def feedback_text(self, record: dict) -> str:
        details = [
            {
                "obligation": c["obligation"],
                "verdict": c["verdict"],
                "expected": c["expected"],
                "evidence": freeze(c["evidence"])[:350],
            }
            for c in record["checks"]
            if c["verdict"] != "supported"
        ]
        text = (
            f"RootCheck H2 {record['id']} result={record['result_id']} "
            f"contract={record['contract']} source={record['source_hash'][:12]}: {record['verdict']}. "
            + (
                freeze(details)
                if details
                else "Declared source/structure checks passed within their stated scope."
            )
            + " Preserve the raw result and source references. If mismatched, verify affected records against the cited source and return a corrected result with replaces='"
            + record["id"]
            + "'. If evidence is ambiguous, retain unresolved status and obtain clarification. "
            "These checks do not establish general semantic correctness, containment or final-answer acceptance."
        )
        if len(text) <= self.feedback_limit:
            return text
        # Preserve an actionable header and recovery instruction, with full findings in the ledger.
        prefix = f"RootCheck H2 {record['id']}: {record['verdict']}; contract={record['contract']}; source={record['source_hash'][:12]}. "
        tail = f" Verify the cited source; return a corrected outcome with replaces='{record['id']}', or retain unresolved status. Full findings remain in the ledger; this is advisory, not final acceptance."
        remaining = max(0, self.feedback_limit - len(prefix) - len(tail))
        return prefix + freeze(details)[:remaining] + tail

    @contextmanager
    def feedback(self, prompt: list[dict]) -> Iterator[list[dict]]:
        """CP5: deliver pending findings outside truncatable REPL stdout.

        Delivery means the model client returned after receiving this message, not
        a guarantee that the model understood it. A failed dispatch is retained.
        """
        pending = [
            r
            for r in self._records.values()
            if r["node"] == self._node.get()
            and r["feedback_status"] == "pending"
            and "feedback" in r
        ]
        pending.sort(key=lambda r: r["verdict"] == "supported")
        selected = []
        used = 0
        for record in pending:
            text = record["feedback"]
            size = len(text) + (2 if selected else 0)
            if used + size > self.feedback_limit:
                break  # Retain undelivered findings; never silently mark truncated findings delivered.
            selected.append(record)
            used += size
        message = "\n\n".join(record["feedback"] for record in selected)
        actual = [*prompt, {"role": "user", "content": message}] if selected else prompt
        attempts = [
            {"node": self._node.get(), "message": r["feedback"], "status": "dispatching"}
            for r in selected
        ]
        for record, attempt in zip(selected, attempts, strict=True):
            record["delivery_attempts"].append(attempt)
        try:
            yield actual
        except BaseException:
            for attempt in attempts:
                attempt["status"] = "dispatch_failed"
            raise
        else:
            for record, attempt in zip(selected, attempts, strict=True):
                attempt["status"] = record["feedback_status"] = "delivered_to_client"
                attempt["client_response_received"] = True
