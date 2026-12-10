"""Official RLM with a text-preserving credential-free BaseLM transport seam."""

import asyncio
import json
import time
import uuid
from pathlib import Path
from threading import Lock
from unittest.mock import patch

from rlm.clients.base_lm import BaseLM
from rlm.core import rlm as core
from rlm.core.types import ModelUsageSummary, UsageSummary
from rlm.logger import RLMLogger

from .observation import ACTION, BATCH, NODE, SLOT, Observer


class Mailbox:
    def __init__(self, work: Path):
        self.work = work

    def __call__(self, request):
        identifier = uuid.uuid4().hex
        request = {**request, "request_id": identifier}
        temporary = self.work / "inbox" / (identifier + ".tmp")
        temporary.write_text(
            json.dumps(request, ensure_ascii=False, allow_nan=False), encoding="utf-8"
        )
        temporary.replace(temporary.with_suffix(".json"))
        output = self.work / "outbox" / (identifier + ".json")
        while not output.exists():
            time.sleep(0.01)
        return json.loads(output.read_text(encoding="utf-8"))


class RecordingClient(BaseLM):
    def __init__(self, transport, observer, **kwargs):
        super().__init__(**kwargs)
        self.transport, self.observer = transport, observer
        self.lock = Lock()
        self.usage = {}
        self.last = ModelUsageSummary(0, 0, 0)

    def completion(self, prompt, model=None):
        selected = model or self.model_name
        request = {
            "model": selected,
            "prompt": prompt,
            "sampling_args": self.sampling_args,
            "node": NODE.get(),
            "action": ACTION.get(),
            "slot": SLOT.get(),
        }
        event = self.observer.emit("provider_request", **request)
        response = self.transport(request)
        usage = response["usage"]
        with self.lock:
            row = self.usage.setdefault(selected, [0, 0, 0, 0.0])
            row[0] += 1
            row[1] += usage["prompt_tokens"]
            row[2] += usage["completion_tokens"]
            row[3] += float(usage["cost"])
            self.last = ModelUsageSummary(
                1, usage["prompt_tokens"], usage["completion_tokens"], float(usage["cost"])
            )
        content = response["choices"][0]["message"]["content"]
        self.observer.emit("provider_return", dispatch=event, response=response, content=content)
        return content

    async def acompletion(self, prompt, model=None):
        batch = BATCH.get()
        slot = SLOT.get()
        if batch:
            slot = batch["next"]
            if batch["prompts"][slot] != prompt:
                raise ValueError("Pinned batch invocation order changed")
            batch["next"] += 1
        token = SLOT.set(slot)
        try:
            return await asyncio.to_thread(self.completion, prompt, model)
        finally:
            SLOT.reset(token)

    def get_usage_summary(self):
        with self.lock:
            return UsageSummary(
                {model: ModelUsageSummary(*row) for model, row in self.usage.items()}
            )

    def get_last_usage(self):
        return self.last


def run(request: dict, work: Path, *, transport=None) -> dict:
    configuration = request["config"]
    model = configuration["models"][request.get("domain", "pairs")]
    with (work / "events.jsonl").open("x", encoding="utf-8") as stream:

        def sink(event):
            stream.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")
            stream.flush()

        observer = Observer(sink=sink)
        observer.run_id = request["run_id"]
        logger = RLMLogger()
        transport = transport or Mailbox(work)

        def client(backend, kwargs):
            if backend != "openrouter":
                raise ValueError("Unexpected runtime backend")
            return RecordingClient(transport, observer, **kwargs)

        if request.get("instrumented", True):
            observer.install()
        try:
            with patch.object(core, "get_client", client):
                with core.RLM(
                    backend="openrouter",
                    backend_kwargs={"model_name": model["root"]},
                    other_backends=["openrouter"],
                    other_backend_kwargs=[{"model_name": model["helper"]}],
                    sampling_args={
                        "max_tokens": 32768,
                        "reasoning_effort": model["reasoning_effort"],
                        "seed": 20261210,
                    },
                    sub_sampling_args={
                        "max_tokens": 32768,
                        "reasoning_effort": model["reasoning_effort"],
                        "seed": 20261210,
                    },
                    environment="local",
                    max_depth=configuration["max_depth"],
                    max_iterations=configuration["max_iterations"],
                    max_concurrent_subcalls=1,
                    persistent=False,
                    compaction=False,
                    orchestrator=False,
                    stream=False,
                    experimental_spec_ptc=False,
                    logger=logger,
                    verbose=False,
                ) as runtime:
                    result = runtime.completion(request["context"], root_prompt=request["query"])
                    observer.emit(
                        "run_return",
                        content=result.response,
                        native_usage=result.usage_summary.to_dict(),
                    )
                    return {
                        "response": result.response,
                        "trajectory": logger.get_trajectory(),
                        "native_usage": result.usage_summary.to_dict(),
                    }
        finally:
            observer.close()
