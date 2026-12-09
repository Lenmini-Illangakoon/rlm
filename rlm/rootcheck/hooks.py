"""Small opt-in hooks around official RLM execution, preserving the disabled path."""

from contextlib import nullcontext
from functools import wraps
from inspect import signature


def checked_completion(function):
    @wraps(function)
    def call(owner, prompt, *args, **kwargs):
        checker = owner.rootcheck
        if checker is None or not checker.enabled:
            return function(owner, prompt, *args, **kwargs)
        instruction = kwargs.get("root_prompt", args[0] if args else None)
        with checker.node(owner.depth, prompt, instruction):
            return function(owner, prompt, *args, **kwargs)

    return call


def checked_delegation(route: str):
    def decorate(function):
        call_signature = signature(function)

        @wraps(function)
        def call(env, *args, outcome: str | None = None, replaces: str | None = None, **kwargs):
            checker = env.rootcheck
            if checker is None or not checker.enabled:
                return function(env, *args, **kwargs)
            if outcome is None:
                checker.coverage("untagged_delegation", route=route)
                return function(env, *args, **kwargs)
            bound = call_signature.bind(env, *args, **kwargs)
            bound.apply_defaults()
            inputs = {key: value for key, value in bound.arguments.items() if key != "self"}
            actual_route = route
            if route == "recursive":
                actual_route = (
                    "genuine_child"
                    if env.subcall_fn is not None and env.rootcheck_child_enabled
                    else "depth_limit_plain"
                )
            action = checker.begin(
                outcome, "plain" if route == "plain" else actual_route, inputs, replaces=replaces
            )
            try:
                with checker.delegation(action):
                    raw = function(env, *args, **kwargs)
            except BaseException as exc:
                checker.complete(action, None, execution_status=type(exc).__name__)
                raise
            # Official helpers return several exceptions as strings. Preserve that
            # distinction instead of pretending every returned string is execution success.
            status = "error_text" if raw.startswith("Error:") else "returned"
            checker.complete(action, raw, execution_status=status)
            return raw  # Observation/feedback policy: no containment claim.

        return call

    return decorate


def checked_python(function):
    @wraps(function)
    def call(env, code: str):
        checker = env.rootcheck
        if checker is None or not checker.enabled:
            return function(env, code)
        block = {"code": code, "declarations": []}
        env.rootcheck_block = block
        env.rootcheck_namespace = {}
        try:
            result = function(env, code)
            if not block["declarations"]:
                checker.coverage("python_block_without_direct_declaration")
            for variable, action in block["declarations"]:
                present = variable in env.rootcheck_namespace
                status = (
                    "python_error" if result.stderr else "returned" if present else "missing_result"
                )
                checker.complete(
                    action, env.rootcheck_namespace.get(variable), execution_status=status
                )
            return result
        finally:
            env.rootcheck_block = None
            env.rootcheck_namespace = {}

    return call


def feedback_context(owner, prompt):
    checker = owner.rootcheck
    return (
        checker.feedback(prompt) if checker is not None and checker.enabled else nullcontext(prompt)
    )
