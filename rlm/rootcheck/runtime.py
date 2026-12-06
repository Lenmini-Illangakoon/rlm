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
        self._run_count = 0
        self._node: ContextVar[str | None] = ContextVar("rootcheck_node", default=None)
        self._parent_action: ContextVar[str | None] = ContextVar(
            "rootcheck_parent_action", default=None
        )

    def snapshot(self) -> dict:
        return json.loads(freeze({"nodes": self._nodes, "actions": list(self._records.values())}))

    def instructions(self) -> str:
        contracts = [
            {"name": name, "subgoal": json.loads(spec)["subgoal"]}
            for name, spec in self._contracts.items()
        ]
        return (
            "RootCheck H2 is enabled for explicitly declared outcomes. Registered task-authored contracts: "
            + freeze(contracts)
            + ". Use llm_query(prompt, outcome='contract_name') or "
            "rlm_query(instruction, context, outcome='contract_name') for a matching subgoal. "
            "The exact registered source must be supplied. Retain raw returns. For a direct Python result, "
            "call declare_outcome('contract_name', 'new_variable', inputs=source_payload) before assigning "
            "that new variable in the same block. Corrected calls/declarations may supply replaces='action_id'. "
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
        specification = self._contracts[contract]  # Unknown host contract fails before dispatch.
        if replaces is not None:
            prior = self._records[replaces]
            if prior["node"] != self._node.get():
                raise ValueError("Replacement must refer to a result in this RLM node")
            if "result_json" not in prior:
                raise ValueError("Replacement requires a completed earlier outcome")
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
        record["result_json"] = freeze(raw)
        record["result_hash"] = fingerprint(raw)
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
        return (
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
        selected = []
        used = 0
        for record in pending:
            text = record["feedback"]
            if used + len(text) > self.feedback_limit:
                break  # Retain undelivered findings; never silently mark truncated findings delivered.
            selected.append(record)
            used += len(text)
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
