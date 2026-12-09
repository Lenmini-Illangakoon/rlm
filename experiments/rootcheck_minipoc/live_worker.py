"""Worker overlay body, appended to the existing credential-free BrokerClient.

Only this module's source is staged, not tasks.py, the reference solver or evaluator.
The host copies it into the archived broker_client module after its transport class.
"""

from contextlib import ExitStack, contextmanager
from math import isfinite
from unittest.mock import patch

from rlm.environments.local_repl import LocalREPL
from rlm.rootcheck import OutcomeContract, RootCheck


def serializable_observation(value):
    """Describe non-JSON observed floats without changing the actual Python value."""
    if type(value) is float and not isfinite(value):
        return {"unobserved": "non-finite Python float"}
    if type(value) is dict:
        return {key: serializable_observation(item) for key, item in value.items()}
    if type(value) is list:
        return [serializable_observation(item) for item in value]
    return value


@contextmanager
def rootcheck_observation(checker, emit):
    """Observe existing checkpoint transitions without changing their arguments/results."""
    begin, complete = checker.begin, checker.complete
    feedback, coverage, node = checker.feedback, checker.coverage, checker.node

    def action_record(action):
        return next(r for r in checker.snapshot()["actions"] if r["id"] == action)

    def observed_begin(*args, **kwargs):
        action = begin(*args, **kwargs)
        emit("rootcheck_cp1", record=action_record(action))
        return action

    def observed_complete(action, *args, **kwargs):
        result = complete(action, *args, **kwargs)
        record = action_record(action)
        emit("rootcheck_cp3" if record["route"] == "python" else "rootcheck_cp2", record=record)
        emit(
            "rootcheck_feedback_queued",
            action=action,
            status=record["feedback_status"],
            feedback=record["feedback"],
        )
        return result

    def observed_coverage(*args, **kwargs):
        result = coverage(*args, **kwargs)
        emit("rootcheck_coverage", coverage=checker.snapshot().get("coverage", [])[-1])
        return result

    @contextmanager
    def observed_node(*args, **kwargs):
        try:
            with node(*args, **kwargs):
                emit("rootcheck_node_open", record=checker.snapshot()["nodes"][-1])
                yield
        finally:
            emit("rootcheck_nodes_update", nodes=checker.snapshot()["nodes"])

    @contextmanager
    def observed_feedback(prompt):
        before = {r["id"]: len(r["delivery_attempts"]) for r in checker.snapshot()["actions"]}
        selected = []
        try:
            with feedback(prompt) as actual:
                selected = [
                    r["id"]
                    for r in checker.snapshot()["actions"]
                    if len(r["delivery_attempts"]) > before.get(r["id"], 0)
                ]
                for action in selected:
                    emit("rootcheck_cp5_dispatch", record=action_record(action))
                yield actual
        finally:
            for action in selected:
                emit("rootcheck_cp5_delivery", record=action_record(action))

    with ExitStack() as stack:
        for name, wrapper in (
            ("begin", observed_begin),
            ("complete", observed_complete),
            ("feedback", observed_feedback),
            ("coverage", observed_coverage),
            ("node", observed_node),
        ):
            stack.enter_context(patch.object(checker, name, wrapper))
        yield


@contextmanager
def delegation_routing(delegate_model, emit=None):
    """Experiment-only routing; do not let genuine children inherit the root model."""
    from rlm.core import rlm as core

    subcall = core.RLM._subcall
    plain = LocalREPL._llm_query

    def select(requested, path):
        if requested is not None and requested != delegate_model:
            raise ValueError("This experiment permits GPT-5-mini delegation only")
        if emit is not None:
            emit(
                "delegation_model_routing",
                path=path,
                requested_override=requested,
                selected_model=delegate_model,
            )
        return delegate_model

    def routed_subcall(instance, instruction, context, model=None):
        path = "depth_limit_plain" if instance.depth + 1 >= instance.max_depth else "genuine_child"
        return subcall(instance, instruction, context, model=select(model, path))

    def routed_plain(env, prompt, model=None, **kwargs):
        return plain(env, prompt, model=select(model, "plain"), **kwargs)

    with (
        patch.object(core.RLM, "_subcall", routed_subcall),
        patch.object(LocalREPL, "_llm_query", routed_plain),
    ):
        yield


def run(request, work):
    # BrokerClient, Observer and core are defined in the reused transport prefix.
    # Imports are explicit here as well so this file remains statically inspectable.
    import hashlib
    import json
    import uuid
    from pathlib import Path
    from unittest.mock import patch

    from experiments.official_baseline_h2_h5_h6.runners.broker_client import BrokerClient
    from experiments.official_baseline_h2_h5_h6.runners.observe import Observer
    from rlm.core import rlm as core
    from rlm.logger import RLMLogger

    settings = request["h2"]
    contract = OutcomeContract(**settings["contract"])
    checker = RootCheck([contract], enabled=settings["enabled"])
    repo = Path(core.__file__).resolve().parents[2]
    actual = {
        name: hashlib.sha256((repo / name).read_bytes()).hexdigest()
        for name in request["runtime_hashes"]
    }
    if not actual or actual != request["runtime_hashes"]:
        raise RuntimeError("Prepared runtime identity mismatch")
    logger = RLMLogger()
    with (work / "events.jsonl").open("w", encoding="utf-8") as stream:

        def sink(event):
            if event["kind"].startswith("rootcheck_") or event["kind"] in {
                "python_result",
                "actual_return",
                "provider_dispatch",
                "node_failure",
            }:
                event["h2_ledger"] = checker.snapshot()
            stream.write(
                json.dumps(serializable_observation(event), ensure_ascii=True, allow_nan=False)
                + "\n"
            )
            stream.flush()

        observer = Observer(sink=sink)
        observer.run_id = settings.get("observation_run_id", "h2-live-" + uuid.uuid4().hex)

        def client(backend, kwargs):
            if backend != "openrouter" or kwargs["model_name"] not in (
                settings["root_model"],
                settings["delegate_model"],
            ):
                raise ValueError("Unapproved model/backend")
            observer.emit(
                "model_client_created",
                model=kwargs["model_name"],
                sampling_args=kwargs.get("sampling_args"),
            )
            return BrokerClient(request["mailbox"], observer, request["synthetic_only"], **kwargs)

        original_setup = core.RLM._setup_prompt
        original_environment = core.get_environment

        def setup(instance, *args, **kwargs):
            messages = original_setup(instance, *args, **kwargs)
            if not settings["enabled"]:
                messages.append({"role": "user", "content": checker.instructions()})
            return messages

        def environment(name, environment_kwargs):
            # Protocol-matched control: accept the same API, but do not validate/log findings.
            kwargs = dict(environment_kwargs)
            if not settings["enabled"]:
                kwargs["rootcheck"] = checker
            env = original_environment(name, kwargs)
            observer.emit(
                "environment_identity",
                environment_id=id(env),
                namespace_id=id(env.locals),
                temp_dir=env.temp_dir,
            )
            return env

        def no_batch(*args, **kwargs):
            if checker.enabled:
                checker.coverage("unsupported_batch")
            raise ValueError("This live protocol permits sequential single calls only")

        runtime = None
        observer.install()
        try:
            with ExitStack() as stack:
                # Capture the observer's factory so environment creation still retains its node map.
                original_environment = core.get_environment
                stack.enter_context(patch.object(core, "get_client", client))
                stack.enter_context(patch.object(core, "get_environment", environment))
                stack.enter_context(patch.object(core.RLM, "_setup_prompt", setup))
                stack.enter_context(delegation_routing(settings["delegate_model"], observer.emit))
                if checker.enabled:
                    stack.enter_context(rootcheck_observation(checker, observer.emit))
                for name in ("_llm_query_batched", "_rlm_query_batched"):
                    stack.enter_context(patch.object(LocalREPL, name, no_batch))
                runtime = core.RLM(
                    backend="openrouter",
                    backend_kwargs={"model_name": settings["root_model"]},
                    other_backends=["openrouter"],
                    other_backend_kwargs=[{"model_name": settings["delegate_model"]}],
                    rootcheck=checker,
                    environment="local",
                    max_depth=settings["max_depth"],
                    max_iterations=settings["max_iterations"],
                    max_concurrent_subcalls=1,
                    custom_system_prompt=settings["system_prompt"],
                    orchestrator=False,
                    sampling_args={
                        "max_tokens": settings["output_tokens"],
                        "reasoning_effort": "medium",
                    },
                    sub_sampling_args={
                        "max_tokens": settings["output_tokens"],
                        "reasoning_effort": "medium",
                    },
                    logger=logger,
                )
                observer.emit(
                    "runtime_identity",
                    source_hashes=actual,
                    rootcheck=checker.enabled,
                    boundary="appcontainer-job",
                    protocol_matched_control=not checker.enabled,
                )
                result = runtime.completion(request["context"], root_prompt=request["query"])
                return {
                    "response": result.response,
                    "trajectory": logger.get_trajectory(),
                    "execution_time": result.execution_time,
                    "usage_summary": result.usage_summary.to_dict(),
                    "h2_ledger": checker.snapshot(),
                }
        finally:
            if runtime is not None:
                runtime.close()
            observer.emit("h2_ledger_final", ledger=checker.snapshot())
            observer.close()
