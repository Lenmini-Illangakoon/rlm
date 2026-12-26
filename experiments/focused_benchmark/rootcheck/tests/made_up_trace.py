"""Write made-up observer events in the layout that observation.py produces."""

from experiments.focused_benchmark.rootcheck.ledger import build_ledger
from experiments.focused_benchmark.rootcheck.models import load_policy

POLICY = load_policy()
RUN = "made-up"
REPL_START = {"context_0": "text", "context": "text", "answer": {"unobserved": "non-builtin value"}}


class MadeUpTrace:
    """Emits events in order. Defaults describe one root node with a loaded context."""

    def __init__(self, inputs=None):
        self.rows = []
        self.locals = dict(REPL_START)
        self.turn = 0
        self.blocks_in_turn = 0
        self.root = self.emit(
            "node_start", node=None, parent_node=None, depth=0, inputs=inputs or {}
        )
        setup = self.emit("python_start", code="context_0 = ...", phase="environment_setup")
        self.result(setup, phase="environment_setup")

    def emit(self, kind, node="root", action=None, **data):
        seq = len(self.rows) + 1
        event = {
            "run_id": RUN,
            "event_id": f"{RUN}:e{seq:05d}",
            "seq": seq,
            "monotonic_ns": seq,
            "kind": kind,
            "node": self.root if node == "root" else node,
            "action": action,
            "slot": None,
            **data,
        }
        self.rows.append({"source": "worker", "event": event})
        return event["event_id"]

    def result(
        self, start, phase="execution", stderr="", final_answer=None, node="root", stdout="", **new
    ):
        self.locals.update(new)
        return self.emit(
            "python_result",
            node=node,
            action=start,
            stdout=stdout,
            stderr=stderr,
            phase=phase,
            execution_time=0.0,
            locals=dict(self.locals),
            final_answer=final_answer,
            exception_detail="",
        )

    def write(self, start, key, value):
        self.emit("answer_write_attempt", action=start, key=key, value=value)

    def capture(self, start, content, **data):
        return self.emit("candidate_capture", action=start, content=content, **data)

    def block(self, code, captures=(), stderr="", stdout="", **new):
        """Run one root block. Each capture is one truthy ready write."""
        start = self.emit("python_start", code=code, phase="execution")
        for content in captures:
            self.write(start, "content", content)
            self.write(start, "ready", True)
            self.capture(start, content)
        final = captures[-1] if captures else None
        self.result(start, stderr=stderr, stdout=stdout, final_answer=final, **new)
        self.blocks_in_turn += 1
        return start

    def end_turn(self, selected=None, response="```repl\n...\n```"):
        self.turn += 1
        event = self.emit(
            "iteration_selection",
            selected=selected,
            iteration=self.turn,
            iteration_time=0.0,
            code_block_count=self.blocks_in_turn,
            response=response,
            prompt=[],
        )
        self.blocks_in_turn = 0
        return event

    def finish(self, content):
        self.emit("actual_return", content=content, model="m", execution_time=0, usage_summary={})
        self.emit("run_return", node=None, content=content, native_usage={})


def build(rows):
    return build_ledger(rows, POLICY)


SUBMIT = 'answer["content"] = text\nanswer["ready"] = True\n'
