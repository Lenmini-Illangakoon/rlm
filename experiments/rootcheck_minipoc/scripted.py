"""Shared deterministic BaseLM fixture for runtime tests and inspectable traces."""

import copy
from collections import defaultdict
from unittest.mock import patch

from rlm import RLM
from rlm.clients.base_lm import BaseLM
from rlm.core.types import ModelUsageSummary, UsageSummary
from rlm.logger import RLMLogger


def block(code: str) -> str:
    return "```repl\n" + code + "\n```"


def finish(expression: str = "'done'") -> str:
    return f"answer['content'] = {expression}\nanswer['ready'] = True"


class Script:
    def __init__(self, root: list[str], helper: list, child: list[str] | None = None):
        self.outputs = {"root": root, "helper": helper, "child": child or []}
        self.counts = defaultdict(int)
        self.requests = []

    def respond(self, prompt, model):
        role = (
            "helper"
            if isinstance(prompt, str)
            else "child"
            if "CHILD_TASK" in prompt[1]["content"]
            else "root"
        )
        index = self.counts[role]
        self.counts[role] += 1
        self.requests.append({"role": role, "prompt": copy.deepcopy(prompt), "model": model})
        output = self.outputs[role][index]
        if isinstance(output, Exception):
            raise output
        return output


class ScriptedLM(BaseLM):
    def __init__(self, model_name, script):
        super().__init__(model_name=model_name)
        self.script = script
        self.calls = 0

    def completion(self, prompt, model=None):
        self.calls += 1
        return self.script.respond(prompt, model or self.model_name)

    async def acompletion(self, prompt, model=None):
        return self.completion(prompt, model)

    def get_usage_summary(self):
        return UsageSummary(
            {self.model_name: ModelUsageSummary(self.calls, self.calls * 10, self.calls * 5)}
        )

    def get_last_usage(self):
        return ModelUsageSummary(1, 10, 5)


def execute(task, script, checker=None, *, max_depth=2, max_iterations=4):
    logger = RLMLogger()
    with patch(
        "rlm.core.rlm.get_client",
        side_effect=lambda backend, kwargs: ScriptedLM(kwargs["model_name"], script),
    ):
        with RLM(
            backend="openai",
            backend_kwargs={"model_name": "script-root"},
            other_backends=["openai"],
            other_backend_kwargs=[{"model_name": "script-helper"}],
            max_depth=max_depth,
            max_iterations=max_iterations,
            max_concurrent_subcalls=1,
            rootcheck=checker,
            logger=logger,
        ) as runtime:
            result = runtime.completion(
                task.document,
                root_prompt="Controlled shipment reconciliation. Preserve current sources and revision precedence.",
            )
    return result, script.requests, logger.get_trajectory()
