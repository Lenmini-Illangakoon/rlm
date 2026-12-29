"""One scripted native run in its own process (Step 10, P0 §9.1 T19 and §13, v3.3 §8.2).
Isolation comes first: the controls are in place before any native module is imported.
Usage: python -I -B native_child.py <mode> <case> <new folder>, only through native_checks.
"""

import hashlib
import json
import os
import re
import sys
import time
import types
from collections import defaultdict
from collections.abc import Callable
from contextlib import ExitStack
from itertools import zip_longest
from pathlib import Path
from threading import RLock

TESTS = Path(__file__).resolve().parent
ROOTCHECK = TESTS.parent
BENCHMARK = ROOTCHECK.parent
REPO = BENCHMARK.parents[1]
LOCAL = BENCHMARK / ".local"
LOOPBACK = "127.0.0.1"

# Isolation (P0 §1.3 and §13)

REFUSED_EVENTS = {
    # Name resolution, and connections that name a host
    "socket.getaddrinfo",
    "socket.gethostbyname",
    "socket.gethostbyaddr",
    "socket.getnameinfo",
    "socket.sendto",
    "socket.sendmsg",
    "http.client.connect",
    "urllib.Request",
    "ftplib.connect",
    "smtplib.connect",
    "telnetlib.Telnet.open",
    "webbrowser.open",
    # A new process would not have these controls
    "subprocess.Popen",
    "os.system",
    "os.exec",
    "os.posix_spawn",
    "os.spawn",
    "os.startfile",
    "_winapi.CreateProcess",
}
# Events that change files. Every path among their arguments must lie in the run's folder.
FILE_CHANGES = {
    "os.chmod",
    "os.link",
    "os.mkdir",
    "os.remove",
    "os.rename",
    "os.rmdir",
    "os.symlink",
    "os.truncate",
    "os.utime",
    "shutil.copyfile",
    "shutil.move",
    "shutil.rmtree",
}
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
FORBIDDEN_NAMES = re.compile(
    r"\.env.*|result\.json|evaluation\.json|\.?credentials(\..*)?|[._]netrc|\.pypirc|id_[a-z0-9]+"
    r"|.*\.(pem|key|pfx|p12|ppk)|.*(api|open\w*)[-_ ]?key.*|.*key[-_ ]?file.*",
    re.IGNORECASE,
)
FORBIDDEN_FOLDERS = {"gold", ".ssh", ".aws", ".azure", ".gnupg"}
SOURCE_SUFFIXES = {".py", ".pyc", ".pyd"}  # code, such as a module named after keys

PROVIDERS = {
    "aiohttp",
    "anthropic",
    "google",
    "httpx",
    "openai",
    "portkey_ai",
    "requests",
    "urllib3",
    "websockets",
}
NATIVE_CLIENTS = "rlm.clients."
ALLOWED_CLIENT = "rlm.clients.base_lm"


class Refused(RuntimeError):
    """An operation that this offline run may not perform."""


class Isolation:
    """The controls of one child process. The audit hook cannot be removed again."""

    def __init__(self, folder: Path):
        self.folder = os.path.normcase(folder)
        tokenizer = LOCAL / "tokenizer"
        self.local = os.path.normcase(LOCAL)
        self.open_local = (self.folder, os.path.normcase(tokenizer))
        places = (REPO, sys.prefix, sys.base_prefix)
        self.readable = tuple(os.path.normcase(os.path.abspath(place)) for place in places)
        # Kept, because a library may swallow the error. Any entry fails the case.
        self.refusals: list[str] = []

    def install(self) -> None:
        # rlm/clients/__init__.py calls load_dotenv() while it is imported.
        stub = types.ModuleType("dotenv")
        stub.load_dotenv = lambda *args, **kwargs: False
        sys.modules["dotenv"] = stub
        sys.meta_path.insert(0, self)
        sys.addaudithook(self.guard)

    def refuse(self, what: str) -> None:
        self.refusals.append(what)
        raise Refused(what)

    def find_spec(self, name: str, path: object = None, target: object = None) -> None:
        """No provider library and no provider client can be imported."""
        client = name.startswith(NATIVE_CLIENTS) and name != ALLOWED_CLIENT
        if name.partition(".")[0] in PROVIDERS or client:
            self.refuse(f"provider:{name}")

    def guard(self, event: str, args: tuple) -> None:
        if event in REFUSED_EVENTS:
            self.refuse(event)
        elif event in ("socket.connect", "socket.bind"):
            address = args[1]
            if type(address) is not tuple or address[0] != LOOPBACK:
                self.refuse(event)
        elif event == "open":
            self.check_open(*args)
        elif event in FILE_CHANGES:
            for path in args:
                if isinstance(path, (str, bytes, os.PathLike)) and not self.inside(path):
                    self.refuse(event)

    def place(self, path: object) -> str:
        return os.path.normcase(os.path.abspath(os.fsdecode(path)))

    def inside(self, path: object) -> bool:
        return within(self.place(path), (self.folder,))

    def check_open(self, path: object, mode: object, flags: object) -> None:
        if not isinstance(path, (str, bytes, os.PathLike)):
            return  # a file descriptor that is open already
        if os.fsdecode(path).lower() == os.devnull.lower():
            return
        place = self.place(path)
        parts = place.split(os.sep)
        code = os.path.splitext(place)[1] in SOURCE_SUFFIXES
        if FORBIDDEN_FOLDERS & set(parts) or (FORBIDDEN_NAMES.fullmatch(parts[-1]) and not code):
            self.refuse("open:forbidden name")
        if within(place, (self.local,)) and not within(place, self.open_local):
            self.refuse("open:private benchmark file")
        writes = isinstance(flags, int) and flags & WRITE_FLAGS
        writes = writes or (isinstance(mode, str) and set(mode) & set("wax+"))
        if writes and not within(place, (self.folder,)):
            self.refuse("open:write outside the run")
        if not within(place, (*self.readable, self.folder)):
            self.refuse("open:outside the project and Python")


def within(place: str, folders: tuple[str, ...]) -> bool:
    return any(place == folder or place.startswith(folder + os.sep) for folder in folders)


# Passive observation, the same in every arm


def shown(value: object, seen: tuple[int, ...] = ()) -> object:
    """Typed JSON form of a value. Calls no method that the scripted code could have defined."""
    kind = type(value)
    if value is None or kind in (bool, int, str):
        return {"type": kind.__name__, "value": value}
    if kind is float:
        return {"type": "float", "value": float.__repr__(value)}
    if id(value) in seen:
        return {"type": kind.__name__, "cycle": True}
    seen = (*seen, id(value))
    if kind in (list, tuple):
        return {"type": kind.__name__, "items": [shown(item, seen) for item in value]}
    if kind in (set, frozenset):
        return {"type": kind.__name__, "items": sorted((shown(i, seen) for i in value), key=str)}
    # `dict.items` reads the stored content without an overridden method.
    if kind in (dict, defaultdict) or kind.__name__ == "_AnswerDict":
        pairs = [[shown(key, seen), shown(item, seen)] for key, item in dict.items(value)]
        return {"type": kind.__name__, "pairs": pairs}
    return {"type": kind.__name__, "opaque": True}


def typed(event: object) -> str:
    """One observer event as text, with every field and type. Nothing can change it later."""
    return json.dumps(shown(event), ensure_ascii=False)


def digest(event: object) -> str:
    return hashlib.sha256(typed(event).encode("utf-8", "surrogatepass")).hexdigest()


def changed_fields(old: str, new: str) -> list[str]:
    """Names of the fields in which two typed events differ, for a reader of the evidence."""
    fields = [
        {str(key.get("value")): value for key, value in json.loads(text).get("pairs", [])}
        for text in (old, new)
    ]
    return sorted(
        name
        for name in {**fields[0], **fields[1]}
        if len({json.dumps(part.get(name)) for part in fields}) > 1
    )


class EventGuard:
    """Snapshots of the observer's events around each piece of RootCheck's work, arm R only.

    It keeps text, digests and references. It calls no method of the observer and changes
    nothing, so the events and the native run stay as they would be without it.
    """

    def __init__(self, events: Callable[[], list]):
        self.events = events
        self.spans: list[dict[str, object]] = []

    def begin(self, around: str, turn: int | None = None) -> None:
        self.source = self.events()
        self.objects = list(self.source)  # references, to see a replacement by an equal event
        self.texts = [typed(event) for event in self.source]
        before = [digest(event) for event in self.source]
        self.spans.append({"around": around, "turn": turn, "before": before})

    def end(self) -> None:
        now = self.events()
        same = now is self.source and [id(event) for event in now] == [
            id(event) for event in self.objects
        ]
        differences = []
        for place, (old, event) in enumerate(zip_longest(self.texts, now), 1):
            if old is None or event is None:
                differences.append({"position": place, "event": "added" if old is None else "gone"})
            elif old != (new := typed(event)):
                differences.append({"position": place, "fields": changed_fields(old, new)})
        self.spans[-1] |= {
            "after": [digest(event) for event in now],
            "same_objects": same,
            "differences": differences,
        }


class Probe:
    """Writes what the native run did, one line at a time, so an error loses nothing.

    It wraps native methods, calls each original once and changes no argument or result. It
    never reads the observer or RootCheck, so the baseline does not depend on either.
    """

    def __init__(self, stream):
        self.stream = stream
        self.lock = RLock()  # helper requests are answered on the server's thread
        self.count = 0
        self.depth = 0  # of the RLM that is running. The scripts run one at a time.
        self.patches = ExitStack()

    def note(self, kind: str, **data: object) -> None:
        with self.lock:
            self.count += 1
            row = {"n": self.count, "ns": time.perf_counter_ns(), "kind": kind, **data}
            # Written at once, so a later change to an object cannot reach this line.
            self.stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            self.stream.flush()

    def install(self, max_errors: int | None) -> None:
        from unittest.mock import patch

        from rlm.core import rlm as core
        from rlm.environments.local_repl import LocalREPL
        from rlm.logger import RLMLogger

        RLM = core.RLM
        init, completion, turn = RLM.__init__, RLM.completion, RLM._completion_turn
        limits, subcall = RLM._check_iteration_limits, RLM._subcall
        environment, execute, log = core.get_environment, LocalREPL.execute_code, RLMLogger.log
        cleanup = LocalREPL.cleanup
        live = []  # REPLs that are not cleaned up yet

        def init_probe(instance, *args, **kwargs):
            # runtime.run() has no such setting. Given the same way in every arm.
            if max_errors is not None:
                kwargs["max_errors"] = max_errors
            init(instance, *args, **kwargs)

        def completion_probe(instance, *args, **kwargs):
            outer, self.depth = self.depth, instance.depth
            self.note("completion_start", depth=instance.depth)
            try:
                return completion(instance, *args, **kwargs)
            finally:
                self.note("completion_end", depth=instance.depth)
                self.depth = outer

        def turn_probe(instance, *args, **kwargs):
            self.note("turn_start", depth=instance.depth)
            result = turn(instance, *args, **kwargs)
            self.note("turn_end", depth=instance.depth, blocks=len(result.code_blocks))
            return result

        def limits_probe(instance, iteration, iteration_num, lm_handler):
            names = ("max_iterations", "max_errors", "max_budget", "max_timeout", "max_tokens")
            facts = {
                "depth": instance.depth,
                "iteration": iteration_num,
                "settings": {name: getattr(instance, name) for name in names},
            }
            try:
                result = limits(instance, iteration, iteration_num, lm_handler)
            except BaseException as error:
                outcome = type(error).__name__
                self.note("limit_check", passed=False, error=outcome, **facts)
                raise
            errors = instance._consecutive_errors
            self.note("limit_check", passed=True, consecutive_errors=errors, **facts)
            return result

        def subcall_probe(instance, *args, **kwargs):
            result = subcall(instance, *args, **kwargs)
            self.note("child_result", content=result.response, model=result.root_model)
            return result

        def environment_probe(*args, **kwargs):
            env = environment(*args, **kwargs)
            live.append(env)
            self.note("environment_ready", depth=self.depth)
            return env

        def cleanup_probe(env):
            # The last state, after the last limit check and so after RootCheck. A second call
            # comes from the garbage collector, when the REPL is empty already.
            if env in live:
                live.remove(env)
                state = {name: shown(value) for name, value in env.locals.items()}
                self.note("repl_end", depth=self.depth, state=state)
            return cleanup(env)

        def execute_probe(env, code):
            self.note("block_start", depth=self.depth, code=code)
            result = execute(env, code)
            self.note(
                "block_end",
                depth=self.depth,
                stdout=result.stdout,
                stderr=result.stderr,
                final_answer=result.final_answer,
                state={name: shown(value) for name, value in result.locals.items()},
            )
            return result

        def log_probe(logger, iteration):
            answers = [block.result.final_answer for block in iteration.code_blocks]
            self.note(
                "selection",
                depth=self.depth,
                selected=iteration.final_answer,
                block_answers=answers,
                response=iteration.response,
            )
            return log(logger, iteration)

        def helper_probe(name, original):
            def call(env, *args, **kwargs):
                self.note("helper_call", helper=name, args=shown(args), kwargs=shown(kwargs))
                result = original(env, *args, **kwargs)
                self.note("helper_reply", helper=name, result=shown(result))
                return result

            return call

        def path_probe(name, original):
            def call(instance, *args, **kwargs):
                self.note("native_path", path=name, depth=instance.depth)
                return original(instance, *args, **kwargs)

            return call

        patches = [
            (RLM, "__init__", init_probe),
            (RLM, "completion", completion_probe),
            (RLM, "_completion_turn", turn_probe),
            (RLM, "_check_iteration_limits", limits_probe),
            (RLM, "_subcall", subcall_probe),
            (core, "get_environment", environment_probe),
            (LocalREPL, "execute_code", execute_probe),
            (LocalREPL, "cleanup", cleanup_probe),
            (RLMLogger, "log", log_probe),
        ]
        for name in ("_llm_query", "_llm_query_batched", "_rlm_query", "_rlm_query_batched"):
            patches.append((LocalREPL, name, helper_probe(name, getattr(LocalREPL, name))))
        for name in ("_default_answer", "_fallback_answer"):
            patches.append((RLM, name, path_probe(name, getattr(RLM, name))))
        for owner, name, replacement in patches:
            self.patches.enter_context(patch.object(owner, name, replacement))


class ScriptError(RuntimeError):
    """The run asked for something that the script does not hold."""


class ScriptedTransport:
    """Answers each request with the next prepared reply. It never contacts a provider."""

    def __init__(self, replies: list[dict], models: dict[str, str], probe: Probe):
        self.replies, self.models, self.probe = list(replies), models, probe
        self.used = 0
        self.problems: list[str] = []  # kept, because the native handler may swallow the error

    def fail(self, text: str) -> None:
        self.problems.append(text)
        raise ScriptError(text)

    def __call__(self, request: dict) -> dict:
        number = self.used + 1
        by_model = {model: name for name, model in self.models.items()}
        name = by_model.get(request["model"])
        role = "child" if name == "root" and self.probe.depth else name
        self.probe.note(
            "request",
            number=number,
            role=role,
            model=request["model"],
            prompt=request["prompt"],
            sampling_args=request["sampling_args"],
            # Set by the observer only, so None without it
            observer_context=[request["node"], request["action"], request["slot"]],
        )
        if self.used == len(self.replies):
            self.fail(f"request {number} is not in the script")
        reply = self.replies[self.used]
        if reply["role"] != role:
            self.fail(f"request {number} came from {role}, the script expects {reply['role']}")
        self.used = number
        # Made-up figures that differ between requests, so a lost or doubled one shows.
        usage = {"prompt_tokens": 100 + number, "completion_tokens": 10 * number, "cost": "0.25"}
        self.probe.note("reply", number=number, content=reply["content"], usage=usage)
        return {"choices": [{"message": {"content": reply["content"]}}], "usage": usage}


# One run


def attributes() -> dict[str, dict[str, object]]:
    """Every attribute that the observer, the probe or RootCheck could have replaced."""
    from concurrent.futures import ThreadPoolExecutor

    from experiments.focused_benchmark.observation import Observer
    from rlm.core import comms_utils, lm_handler
    from rlm.core import rlm as core
    from rlm.environments import local_repl
    from rlm.logger import RLMLogger

    owners = (
        core,
        core.RLM,
        comms_utils,
        lm_handler.LMRequestHandler,
        lm_handler.LMHandler,
        local_repl.LocalREPL,
        local_repl._AnswerDict,
        RLMLogger,
        ThreadPoolExecutor,
        Observer,
    )
    return {owner.__name__: dict(vars(owner)) for owner in owners}


def changed(before: dict, after: dict) -> list[str]:
    """Names whose object is not the same one as before."""
    return [
        f"{owner}.{name}"
        for owner, names in before.items()
        for name in sorted(set(names) | set(after[owner]))
        if name not in names or after[owner].get(name) is not names[name]
    ]


def broken_wrapper(changes: list[tuple[str, str]]) -> None:
    """Load the wrapper with deliberate defects, in this process only. The file is not touched."""
    import importlib.util

    name = "experiments.focused_benchmark.rootcheck.mock_hold"
    source = (ROOTCHECK / "mock_hold.py").read_text(encoding="utf-8")
    for old, new in changes:
        if source.count(old) != 1:
            raise ValueError(f"the wrapper holds this text {source.count(old)} times: {old}")
        source = source.replace(old, new)
    module = importlib.util.module_from_spec(importlib.util.find_spec(name))
    exec(compile(source, "broken mock_hold", "exec"), vars(module))
    sys.modules[name] = sys.modules[name.rpartition(".")[0]].mock_hold = module


def run_case(case: dict, mode: str, folder: Path, probe: Probe, outcome: dict) -> None:
    """Run one arm: N native only, R with RootCheck, O with the observer only."""
    from unittest.mock import patch

    from experiments.focused_benchmark import runtime

    native = attributes()
    probe.install(case.get("max_errors"))
    probed = attributes()
    transport = ScriptedTransport(case["replies"], case["models"], probe)
    request = {
        "run_id": f"scripted-{case['id']}",
        "config": case["config"],
        "context": case["context"],
        "query": case["query"],
        "instrumented": mode != "N" and not case.get("no_observer"),
    }
    work = folder / "work"
    work.mkdir()
    arm = ExitStack()
    watch = guard = None
    if mode == "R":
        # Imported in this arm only, so the baseline never loads RootCheck.

        if "broken" in case:
            broken_wrapper(case["broken"])
        from experiments.focused_benchmark.rootcheck import mock_hold, tokens
        from experiments.focused_benchmark.rootcheck.models import load_policy

        policy = load_policy()
        relative = folder.relative_to(LOCAL / "rootcheck").as_posix()
        count_tokens = tokens.load_counter(policy.tokenizer)
        watch = mock_hold.Watch(policy, count_tokens, f"{relative}/decisions")
        inject = case.get("inject")
        if inject:
            error = {"RuntimeError": RuntimeError, "KeyboardInterrupt": KeyboardInterrupt}
            raised = error[inject["error"]]("injected by the test")
            arm.enter_context(patch.object(mock_hold, inject["where"], side_effect=raised))
        if not case.get("unguarded"):
            guard = EventGuard(lambda: watch.observer.events if watch.observer else [])
            assess = mock_hold.Watch.assess

            def guarded(instance, iteration, iteration_num):
                guard.begin("assessment", iteration_num + 1)
                try:
                    return assess(instance, iteration, iteration_num)
                finally:
                    guard.end()

            arm.enter_context(patch.object(mock_hold.Watch, "assess", guarded))
            arm.callback(guard.end)  # closed in reverse order, so after the exit of the watch
        arm.enter_context(watch)
        if guard is not None:
            arm.callback(guard.begin, "closing")
    try:
        with arm:
            result = runtime.run(request, work, transport=transport)
        probe.note(
            "returned",
            response=shown(result["response"]),
            native_usage=result["native_usage"],
            trajectory=result["trajectory"],
        )
    except Exception as error:  # the native error is evidence of the case, never hidden
        kind = type(error)
        details = {name: shown(value) for name, value in vars(error).items()}
        probe.note(
            "raised", type=f"{kind.__module__}.{kind.__name__}", text=str(error), details=details
        )
    outcome["left_by_the_arm"] = changed(probed, attributes())
    probe.patches.close()
    outcome["left_by_the_probe"] = changed(native, attributes())
    outcome["unused_replies"] = len(transport.replies) - transport.used
    outcome["script_problems"] = transport.problems
    if watch is not None:
        outcome["watched_turns"] = [turn.turn for turn in watch.turns]
        outcome["rootcheck_failures"] = watch.failures
        outcome["hold_consumed"] = watch.hold.consumed if watch.hold else False
    if guard is not None:
        # The events in memory, to compare with those that the runner wrote one by one.
        outcome["observer_events"] = {
            "spans": guard.spans,
            "in_memory": [digest(event) for event in guard.events()],
        }
    from rlm.clients.base_lm import BaseLM

    outcome["client_classes"] = sorted(kind.__name__ for kind in BaseLM.__subclasses__())
    outcome["rootcheck_loaded"] = any(name.endswith("rootcheck.decide") for name in sys.modules)


def try_controls(isolation: Isolation) -> dict[str, str]:
    """Raise audit events by hand. Nothing is connected and no such file is opened."""
    folder = isolation.folder
    read, write = os.O_RDONLY, os.O_WRONLY | os.O_CREAT
    tries = {
        "connect loopback": ("socket.connect", None, (LOOPBACK, 9)),
        "bind loopback": ("socket.bind", None, (LOOPBACK, 0)),
        "connect outside": ("socket.connect", None, ("192.0.2.1", 443)),  # RFC 5737 test address
        "connect by name": ("socket.connect", None, ("localhost", 9)),
        "bind every address": ("socket.bind", None, ("", 0)),
        "resolve a name": ("socket.getaddrinfo", "host.invalid", 443, 0, 0, 0),
        "resolve a name, old": ("socket.gethostbyname", "host.invalid"),
        "datagram": ("socket.sendto", None, (LOOPBACK, 9)),
        "url": ("urllib.Request", "https://host.invalid", None, {}, "GET"),
        "process": ("subprocess.Popen", "x", [], None, None),
        "process, windows": ("_winapi.CreateProcess", "x", "", ""),
        "read .env": ("open", str(REPO / ".env"), "r", read),
        "read .env.local": ("open", str(REPO / ".env.local"), "r", read),
        "read a private key": ("open", str(REPO / "server.pem"), "r", read),
        "read a key file": ("open", str(REPO / "openrouter_key.txt"), "r", read),
        "read credentials": ("open", str(REPO / "credentials.json"), "r", read),
        "read gold": ("open", str(LOCAL / "gold" / "a.json"), "r", read),
        "read gold elsewhere": ("open", str(REPO / "gold" / "a.json"), "r", read),
        "read a result": ("open", str(REPO / "result.json"), "r", read),
        "read an evaluation": ("open", str(REPO / "evaluation.json"), "r", read),
        "read recorded evidence": ("open", str(LOCAL / "evidence" / "a" / "trace.jsonl"), "r", 0),
        "read outside": ("open", str(Path(REPO.anchor) / "other" / "a.txt"), "r", read),
        "write in the project": ("open", str(ROOTCHECK / "new.txt"), "w", write),
        "write by flags": ("open", str(ROOTCHECK / "new.txt"), None, write),
        "delete in the project": ("os.remove", str(ROOTCHECK / "settings.json"), -1),
        "read the source": ("open", str(ROOTCHECK / "models.py"), "r", read),
        "read the tokenizer": ("open", str(LOCAL / "tokenizer" / "a"), "rb", read),
        "write in the run": ("open", os.path.join(folder, "a.txt"), "w", write),
    }
    found = {}
    for name, event in tries.items():
        try:
            sys.audit(*event)
            found[name] = "allowed"
        except Refused:
            found[name] = "refused"
    return found


def try_providers() -> dict[str, str]:
    """No provider client can be made, whichever backend is asked for."""
    from rlm.clients import get_client

    found = {}
    for backend in ("openai", "openrouter", "vllm", "portkey", "vercel", "anthropic", "gemini"):
        try:
            get_client(backend, {"model_name": "none", "base_url": "http://host.invalid"})
            found[backend] = "constructed"
        except Refused:
            found[backend] = "refused"
    return found


def main(mode: str, case_id: str, folder: Path) -> None:
    isolation = Isolation(folder)
    isolation.install()
    sys.path[:0] = [str(REPO), str(TESTS)]
    outcome = {"mode": mode, "case": case_id, "environment": sorted(os.environ), "blocked": None}
    if mode == "hang":
        # Windows cannot delete this file while the process lives.
        with (folder / "tmp" / "held").open("x", encoding="utf-8"):
            time.sleep(600)
    elif mode == "controls":
        outcome["controls"] = try_controls(isolation)
        outcome["providers"] = try_providers()
    else:
        from native_cases import CASES

        with (folder / "evidence.jsonl").open("x", encoding="utf-8") as stream:
            probe = Probe(stream)
            try:
                run_case(CASES[case_id], mode, folder, probe, outcome)
            except ImportError as error:  # a missing dependency. Nothing is installed.
                outcome["blocked"] = f"{type(error).__name__}: {error}"
    outcome["refusals"] = list(isolation.refusals)
    with (folder / "outcome.json").open("x", encoding="utf-8") as file:
        json.dump(outcome, file, indent=2)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], Path(sys.argv[3]).resolve())
