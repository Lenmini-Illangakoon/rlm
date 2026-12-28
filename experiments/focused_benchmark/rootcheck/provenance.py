"""Where the values of a proposal window came from (v3.3 §3.5 and §6.3, Step 6).
Blocks are evaluated again, noting the stored labels, second judgements and helper
replies behind each value, also when they only decided that it was stored. Recorded
code is never executed and no category function is replayed.
"""

import ast
import operator
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from .bindings import skips_rest
from .derivation import Comparison as Agreement
from .derivation import Deriver, Statement
from .evaluator import (
    COMPARISONS,
    CONTAINERS,
    INDEX_ARITHMETIC,
    KEEP_ITEMS,
    Evaluator,
    Frame,
    Library,
    Refused,
    Unknown,
    Unresolved,
    plain,
    recorded,
)
from .identity import Place, Records, Scoped, SourceRecords, joined, target_names
from .ledger import HelperCall, ProposalPrefix
from .marks import NO_MARKS, Marked, Marks, all_bare, bare, leaves, rebuilt
from .names import DefinitionKind
from .program import Program
from .versions import BlockFacts

# Marks a harness call met during evaluation.
HARNESS = "harness."
# The only helper that is followed.
HELPER = "llm_query"
RECORDED_HELPER = "_llm_query"  # the method the observer wraps (observation.py:319)
# These calls move items without combining them.
PASS_ITEMS_ON = KEEP_ITEMS - {"all", "any", "bool", "len"}
# Only equality tests can show agreement between two judgements.
EQUALITY = (ast.Eq, ast.NotEq)


class Origin:
    """A note about values whose origin the evidence does not show."""


UNKNOWN_ORIGIN = Origin()


@dataclass(frozen=True, eq=False)
class Judgement:
    """One call to a root-written function that returns a category. Its result is not replayed."""

    definition_id: str
    block_id: str
    arguments: tuple[Any, ...]  # plain values, with unknown parts left unknown
    reads: tuple[tuple[str, Any], ...]  # the globals that the function reads, by name
    behind: Marks  # notes on everything it was given
    records: Records | None = None  # the source records it was given, None when not settled


@dataclass(frozen=True, eq=False)
class Reply:
    """One helper call. `response` is None when the recorded events do not show the pair."""

    prompt: str
    behind: Marks
    response: str | None
    event_ids: tuple[str, ...]


@dataclass(frozen=True)
class ReplyPart:
    """A helper's reply, or one piece of it once the root has cut it into items."""

    reply: Reply
    key: str | None = None  # of a mapping
    order: int | None = None  # among the pieces that are not blank
    size: int | None = None  # number of those pieces
    content: Any = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class Stored:
    """The category that one record of an attributed result holds, at the attributed version."""

    result: int  # position of the result among those followed
    position: int  # of the record


@dataclass(frozen=True)
class Selected:
    """The value names or shows a record that was chosen by reading these values."""

    by: Marks


@dataclass(eq=False)
class Comparison:
    """One evaluated equality test on values with a known origin."""

    node: ast.Compare
    block_id: str
    statement: int
    left: Any = field(repr=False)
    right: Any = field(repr=False)
    equal: bool | None = None  # None until a snapshot shows an outcome that was not derived
    printed: bool = False  # the outcome was passed to print
    kept_in: set[str] = field(default_factory=set)  # lists that show the outcome by record


@dataclass(frozen=True)
class Outcome:
    """A mark saying that a value holds the result of a comparison."""

    comparison: Comparison


class Pending(Unknown):
    """An unknown value with notes on its origin."""

    def __init__(self, marks: Iterable[Any], shown: list[Any] | None = None):
        super().__init__()
        self.marks = frozenset(marks)
        if shown is not None:
            self.shown = shown  # it stands for the same value

    def reveal(self, found: Any) -> Any:
        return self if isinstance(found, Unknown) else add_marks(found, self.marks)


def own_marks(value: Any) -> Marks:
    """Marks on one value. An unmarked unknown has an unknown origin."""
    if isinstance(value, (Marked, Pending)):
        return value.marks
    return frozenset({UNKNOWN_ORIGIN}) if isinstance(value, Unknown) else NO_MARKS


def marks_of(value: Any) -> Marks:
    """All marks on a value and on its contents."""
    return NO_MARKS.union(*(own_marks(leaf) for leaf in leaves(value)))


def add_marks(value: Any, marks: Marks) -> Any:
    """A copy of the value with these notes on everything inside it."""

    def change(leaf: Any) -> Any:
        if isinstance(leaf, Unknown):
            return Pending(own_marks(leaf) | marks, leaf.shown)
        return Marked(bare(leaf), own_marks(leaf) | marks)

    return rebuilt(value, change) if marks else value


def chosen_by(marks: Marks) -> Marks:
    """Notes for a record that a condition on these values has chosen."""
    kept = {mark for mark in marks if isinstance(mark, (Outcome, Selected))}
    read = marks - kept
    return frozenset(kept | ({Selected(read)} if read else set()))


def single_outcomes(levels: Iterable[Marks]) -> set[Outcome]:
    """Outcomes that a value or condition shows one by one, not as a total over records."""
    found: set[Outcome] = set()
    for marks in levels:
        outcomes = [mark for mark in marks if isinstance(mark, Outcome)]
        nodes = [outcome.comparison.node for outcome in outcomes]
        found |= {o for o in outcomes if nodes.count(o.comparison.node) == 1}
    return found


def pieces(found: Any, marks: Marks) -> Any:
    """Note on each item of a cut reply which piece of the reply it is."""
    whole = [m for m in marks if isinstance(m, ReplyPart) and m.size is None]
    if len(whole) != 1 or not isinstance(found, (list, dict)):
        return add_marks(found, marks)
    (part,), others = whole, marks - set(whole)
    keyed = isinstance(found, dict)
    items = list(found.items()) if keyed else list(enumerate(found))
    full = [key for key, item in items if not (isinstance(item, str) and not item.strip())]

    def noted(key: Any, item: Any) -> Any:
        piece = replace(
            part,
            key=str(key) if keyed else None,
            order=full.index(key) if key in full else None,
            size=len(full),
            content=item,
        )
        return add_marks(item, others | {piece})

    if keyed:
        return {key: noted(key, item) for key, item in items}
    return [noted(key, item) for key, item in items]


def loop_names(node: ast.For) -> set[str]:
    """Names that differ from record to record: the targets, and what is worked out from them."""
    names = {child.id for child in ast.walk(node.target) if isinstance(child, ast.Name)}
    before = -1
    while before != len(names):
        before = len(names)
        for child in ast.walk(node):
            if isinstance(child, ast.Assign) and names & read_names(child.value):
                names |= {
                    part.id
                    for target in child.targets
                    for part in ast.walk(target)
                    if isinstance(part, ast.Name)
                }
    return names


def read_names(node: ast.AST) -> set[str]:
    return {child.id for child in ast.walk(node) if isinstance(child, ast.Name)}


class Tracer(Evaluator):
    """The restricted evaluator with notes on the origin of every value."""

    def __init__(self, program: Program, helpers: Mapping[str, list[Reply]]):
        super().__init__(program)
        self.helpers = helpers  # recorded calls by block
        self.used: set[Reply] = set()
        self.namespaces: dict[str, dict[str, Any]] = {}  # of finished blocks
        self.comparisons: list[Comparison] = []
        self.compared: set[ast.Compare] = set()  # evaluated at least once
        self.judged: dict[ast.Call, list[Judgement]] = {}  # what each written call gave
        self.control: list[Marks] = []  # what decided that the current statement runs
        self.deciding: dict[ast.If, Marks] = {}
        self.varying: list[set[str]] = []
        self.by_record = True  # whether the current print names a record
        self.tested: Marks = NO_MARKS
        self.statement = 0
        self.records = SourceRecords(self)
        self.looped: list[Place] = []  # the records behind the items of each active loop
        self.calls: list[tuple[ast.Call, Frame | None]] = []  # that are being evaluated

    def run(self, statement: ast.stmt) -> None:
        self.control, self.varying, self.tested = [], [], NO_MARKS
        self.looped, self.calls = [], []
        count, compared = len(self.comparisons), set(self.compared)
        try:
            super().run(statement)
        except Unresolved:
            del self.comparisons[count:]
            self.compared = compared
            self.records.forget()
            raise

    # What decides a statement

    @property
    def governing(self) -> Marks:
        return NO_MARKS.union(*self.control)

    def execute(self, node: ast.stmt) -> str | None:
        if not isinstance(node, ast.If) or node.orelse:
            return super().execute(node)
        self.tick()
        found = self.evaluate(node.test)
        self.deciding[node] = marks_of(found)
        if not bool(found):
            self.not_run(node.body, marks_of(found))
            return None
        self.control.append(marks_of(found))
        ended = self.body(node.body)
        self.control.pop()
        return ended

    def body(self, statements: list[ast.stmt]) -> str | None:
        depth, ended = len(self.control), None
        for index, statement in enumerate(statements):
            ended = self.execute(statement)
            if isinstance(statement, ast.If) and skips_rest(statement):
                marks = self.deciding[statement]
                if ended is not None:
                    self.not_run(statements[index + 1 :], marks)
                self.control.append(marks)
            if ended is not None:
                break
        del self.control[depth:]
        return ended

    def not_run(self, statements: list[ast.stmt], marks: Marks) -> None:
        """What a statement leaves unchanged tells as much about its condition as a change."""
        levels = [marks, *self.control]
        marks |= self.governing
        if not marks:
            return
        for child in (child for statement in statements for child in ast.walk(statement)):
            if isinstance(child, ast.Assign):
                for target in child.targets:
                    name = getattr(target, "id", None)
                    if name in self.names and not isinstance(self.names[name], CONTAINERS):
                        self.names[name] = add_marks(self.names[name], marks)
            elif isinstance(child, ast.Call):
                self.keep_outcomes(child, levels)

    def loop(self, node: ast.For) -> None:
        self.varying.append(loop_names(node))
        self.looped.append(self.records.items(node.iter, None))
        super().loop(node)
        self.looped.pop()
        self.varying.pop()

    def entered(self, node: ast.For, position: int) -> None:
        self.records.entered(node.target, self.looped[-1](position))

    def names_a_record(self, node: ast.expr) -> bool:
        return bool(read_names(node) & set().union(*self.varying))

    def under_control(self, value: Any, node: ast.expr) -> Any:
        """Note on a stored value what decided that it was stored.

        A condition may choose which records are stored. Anything else that is stored under a
        condition could spell out what the condition read.
        """
        marks = self.governing
        if not marks:
            return value
        if isinstance(node, (ast.Tuple, ast.List)) and isinstance(value, (tuple, list)):
            items = [
                self.under_control(item, part) for item, part in zip(value, node.elts, strict=True)
            ]
            return type(value)(items)
        if isinstance(value, CONTAINERS) and isinstance(node, ast.Name):
            raise Refused("container bound under a followed condition")
        if not self.names_a_record(node):
            return add_marks(value, marks)
        return add_marks(value, chosen_by(marks))

    def bind(self, targets: list[ast.expr], value: ast.expr, found: Any) -> None:
        behind = self.records.of(value, None)
        super().bind(targets, value, self.under_control(found, value))
        self.records.bound(targets, value, behind)

    def added(self, node: ast.Call, changed: Any) -> Any:
        value = self.under_control(self.evaluate(node.args[0]), node.args[0])
        self.keep_outcomes(node, [*map(own_marks, leaves(value)), *self.control])
        self.records.added(changed, node.args[0])
        return value

    def keep_outcomes(self, node: ast.Call, levels: Iterable[Marks]) -> None:
        """An append to a named list can show the outcome of a comparison for its record."""
        function = node.func
        if (
            isinstance(function, ast.Attribute)
            and function.attr == "append"
            and isinstance(function.value, ast.Name)
            and len(node.args) == 1
            and (self.names_a_record(node.args[0]) or not self.varying)
        ):
            for outcome in single_outcomes(levels):
                outcome.comparison.kept_in.add(function.value.id)

    # Expressions

    def single(self, value: Any, marks: Marks) -> Any:
        """Notes for one value. A container cannot take any without becoming another object."""
        if marks and isinstance(value, CONTAINERS):
            raise Refused("container reached through a followed value")
        return add_marks(value, marks)

    def truth(self, node: ast.expr, frame: Frame | None = None) -> bool:
        found = self.evaluate(node, frame)
        self.tested |= marks_of(found)
        return bool(found)

    def evaluate(self, node: ast.expr, frame: Frame | None = None) -> Any:
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            self.tick()
            found = self.evaluate(node.operand, frame)
            return add_marks(not bool(found), marks_of(found))
        return super().evaluate(node, frame)

    def either(self, node: ast.BoolOp, frame: Frame | None) -> Any:
        stops, marks = isinstance(node.op, ast.Or), NO_MARKS
        for value in node.values:
            found = self.evaluate(value, frame)
            marks |= marks_of(found)
            if bool(found) is stops:
                break
        return self.single(found, marks)

    def compare(self, node: ast.Compare, frame: Frame | None) -> Any:
        """Evaluate a comparison and note it for Question C."""
        self.compared.add(node)
        left, marks = self.evaluate(node.left, frame), NO_MARKS
        single = len(node.ops) == 1 and isinstance(node.ops[0], EQUALITY)
        for op, comparator in zip(node.ops, node.comparators, strict=True):
            right = self.evaluate(comparator, frame)
            marks |= marks_of(left) | marks_of(right)
            if isinstance(left, Unknown) or isinstance(right, Unknown):
                if not single or self.trying:
                    raise Unresolved("comparison with an unknown value")
                return Pending(marks | {self.noted(node, left, right, None)})
            sides = bare(left), bare(right)
            if isinstance(op, (ast.Is, ast.IsNot)) and None not in sides:
                raise Refused("identity of objects")
            found = self.apply(COMPARISONS[type(op)], sides)
            if single and marks:
                equal = found if isinstance(op, ast.Eq) else not found
                return Marked(found, marks | {self.noted(node, left, right, equal)})
            if not found:
                break
            left = right
        return add_marks(found, marks)

    def noted(self, node: ast.Compare, left: Any, right: Any, equal: bool | None) -> Outcome:
        """Keep each equality comparison with both sides."""
        found = Comparison(node, self.block_id, self.statement, left, right, equal)
        self.comparisons.append(found)
        return Outcome(found)

    def item(self, node: ast.Subscript, frame: Frame | None) -> Any:
        return self.single(*self.reached(node, frame))

    def reached(self, node: ast.expr, frame: Frame | None) -> tuple[Any, Marks]:
        """A value and the notes on the way to it, so `marked[i][1]` can pass a container."""
        if not isinstance(node, ast.Subscript):
            found = self.evaluate(node, frame)
            return found, own_marks(found)
        base, marks = self.reached(node.value, frame)
        index = self.index(node.slice, frame)
        if isinstance(base, Unknown) or isinstance(index, Unknown):
            raise Unresolved("item of an unknown value")
        if not isinstance(bare(base), (str, list, tuple, dict, range, re.Match)):
            raise Refused("subscript")
        found = self.apply(operator.getitem, (bare(base), bare(index)))
        return found, marks | own_marks(found) | marks_of(index)

    def index(self, node: ast.expr, frame: Frame | None) -> Any:
        if not isinstance(node, ast.BinOp):
            return self.evaluate(node, frame)
        sides = [self.index(node.left, frame), self.index(node.right, frame)]
        left, right = map(bare, sides)
        if type(node.op) not in INDEX_ARITHMETIC or type(left) is not int or type(right) is not int:
            raise Refused("arithmetic")
        return add_marks(
            self.apply(INDEX_ARITHMETIC[type(node.op)], (left, right)), marks_of(sides)
        )

    def text(self, node: ast.JoinedStr, frame: Frame) -> Any:
        found, marks = [], NO_MARKS
        for part in node.values:
            if isinstance(part, ast.Constant):
                found.append(part.value)
                continue
            if part.conversion != -1 or part.format_spec is not None:
                raise Refused("format of a text")
            value = self.evaluate(part.value, frame)
            marks |= marks_of(value)
            found.append(super().library("builtins.str", [all_bare(value)], {}))
        return add_marks("".join(found), marks)

    def frames(
        self, node: ast.ListComp | ast.GeneratorExp, frame: Frame | None, depth: int = 0
    ) -> Iterator[Frame]:
        if depth == len(node.generators):
            yield Frame({}, frame)
            return
        generator = node.generators[depth]
        items = self.iterate(self.evaluate(generator.iter, frame))
        behind = self.records.items(generator.iter, frame)
        for position, value in enumerate(items):
            self.tick()
            sources = dict.fromkeys(target_names(generator.target), behind(position))
            inner = Scoped(self.targets(generator.target, value), frame, sources=sources)
            before, self.tested = self.tested, NO_MARKS
            passed = all(self.truth(test, inner) for test in generator.ifs)
            chosen, self.tested = self.tested, before | self.tested
            if passed:
                if chosen:
                    note = chosen_by(chosen)
                    inner.names = {n: add_marks(v, note) for n, v in inner.names.items()}
                yield from self.frames(node, inner, depth + 1)

    # Calls

    def lookup(self, name: str, frame: Frame | None) -> Any:
        try:
            return super().lookup(name, frame)
        except Unresolved:
            while frame is not None and frame.block_id is None:
                frame = frame.outer
            if frame is not None or self.hidden or name not in self.catalogue.harness:
                raise
            return Library(f"{HARNESS}{name}")

    def call(self, node: ast.Call, frame: Frame | None) -> Any:
        self.calls.append((node, frame))
        found = self.called(node, frame)
        self.calls.pop()
        return found

    def called(self, node: ast.Call, frame: Frame | None) -> Any:
        if isinstance(node.func, ast.Name) and node.func.id == "print":
            named = any(self.names_a_record(item) for item in node.args)
            self.by_record = named or not self.varying
        if not any(isinstance(item, ast.GeneratorExp) for item in node.args):
            return super().call(node, frame)
        before, self.tested = self.tested, NO_MARKS
        found = super().call(node, frame)  # only `all` takes one
        marks, self.tested = self.tested, before
        return add_marks(found, marks)

    def function(self, definition_id: str, arguments: list[Any], named: dict[str, Any]) -> Any:
        """A classifier call is noted as a Judgement; its result stays unknown."""
        definition = self.catalogue.definitions[definition_id]
        found = super().function(definition_id, arguments, named)
        if definition.kind is not DefinitionKind.FUNCTION or not definition.returns_category:
            return found
        given = [*arguments, *(named[name] for name in sorted(named))]
        reads = [
            (name, self.global_value(block_id, name))
            for name, block_id in sorted(
                (name, block_id) for block_id, name in self.program.global_reads([definition_id])
            )
        ]
        for item in self.program.functions([definition_id]):  # fixed when it was defined
            reads += [(name, Unknown()) for name in self.program.defaults(item)]
        node, frame = self.calls[-1]
        inputs = [*node.args, *(item.value for item in node.keywords)]
        records = joined(self.records.of(item, frame) for item in inputs)
        judged = Judgement(
            definition_id=definition_id,
            block_id=self.block_id,
            arguments=tuple(plain(value) for value in given),
            reads=tuple((name, plain(value)) for name, value in reads),
            behind=marks_of([*given, *(value for _, value in reads)]),
            records=records or None,
        )
        self.judged.setdefault(node, []).append(judged)
        return Pending({judged})

    def global_value(self, block_id: str, name: str) -> Any:
        """A global as a function sees it, in the block that defined the function."""
        names = self.names if block_id == self.block_id else self.namespaces.get(block_id, {})
        return names.get(name, Unknown())

    def library(self, path: str, arguments: list[Any], named: dict[str, Any]) -> Any:
        if path.startswith(HARNESS):
            return self.ask(path.removeprefix(HARNESS), arguments, named)
        if path == "builtins.print":
            return self.show(arguments, named)
        marks = marks_of([*arguments, *named.values()])
        if not marks:
            return super().library(path, arguments, named)
        last = path.rsplit(".", 1)[-1]
        if last == "range":
            raise Refused("count that depends on a followed value")
        if last == "len" and isinstance(arguments[0], CONTAINERS):
            return super().library(path, arguments, named)  # how many, never which
        if last in PASS_ITEMS_ON:
            return super().library(path, [bare(value) for value in arguments], named)
        given = [all_bare(value) for value in arguments]
        found = super().library(path, given, {k: all_bare(v) for k, v in named.items()})
        return pieces(found, marks)

    def show(self, arguments: list[Any], named: dict[str, Any]) -> None:
        """Note which comparison outcomes a print makes visible."""
        if "file" in named:
            raise Refused("print to a file")
        levels = [*map(own_marks, leaves(arguments)), *(self.control if self.by_record else ())]
        for outcome in single_outcomes(levels):
            outcome.comparison.printed = True

    def ask(self, helper: str, arguments: list[Any], named: dict[str, Any]) -> Any:
        """A recorded helper call. RootCheck never asks anything itself."""
        given = arguments[0] if arguments else named.get("prompt")
        if helper != HELPER or self.trying or not isinstance(bare(given), str):
            raise Refused("helper call")
        waiting = [
            reply
            for reply in self.helpers.get(self.block_id, [])
            if reply.prompt == bare(given) and reply not in self.used
        ]
        if not waiting:
            unseen = Reply(bare(given), marks_of(given), None, ())
            return Pending({ReplyPart(unseen)})
        found = waiting[0]
        self.used.add(found)
        asked = Reply(found.prompt, marks_of(given), found.response, found.event_ids)
        if asked.response is None:
            return Pending({ReplyPart(asked)})
        return Marked(asked.response, {ReplyPart(asked)})

    def method(self, value: Any, name: str, arguments: list[Any], named: dict[str, Any]) -> Any:
        given = marks_of([*arguments, *named.values()])
        if isinstance(value, (list, tuple, dict)):
            if name == "get":
                found = super().method(value, name, [bare(arguments[0]), *arguments[1:]], named)
                missing = bare(arguments[0]) not in value
                if missing and not isinstance(found, CONTAINERS):
                    given |= marks_of(value)  # that there is no entry tells about the entries
                return self.single(found, given)
            found = super().method(value, name, arguments, named)
            return add_marks(found, given | marks_of(value)) if type(found) is int else found
        marks = given | own_marks(value)
        if not marks:
            return super().method(value, name, arguments, named)
        plain_named = {key: all_bare(item) for key, item in named.items()}
        found = super().method(bare(value), name, [all_bare(a) for a in arguments], plain_named)
        return pieces(found, marks)


def recorded_replies(prefix: ProposalPrefix) -> dict[str, list[Reply]]:
    """The prompt and response of each root helper call, by block, as the observer saw them."""
    ledger, found = prefix.ledger, {}

    def text(value: Any) -> str | None:
        return value if isinstance(value, str) else None

    def read(call: HelperCall) -> Reply | None:
        inputs = ledger.event(call.start_id).raw.get("inputs")
        given = inputs if isinstance(inputs, Mapping) else {}
        prompt = text((*given.get("args", ()), given.get("kwargs", {}).get("prompt"))[0])
        if prompt is None:
            return None
        ids = tuple(event_id for event_id in (call.start_id, call.return_id) if event_id)
        shown = ledger.event(call.return_id).raw.get("result") if call.return_id else None
        return Reply(prompt, NO_MARKS, text(shown), ids)

    for call in ledger.helper_calls:
        reply = read(call) if call.helper == RECORDED_HELPER else None
        if reply is not None and call.block_id is not None:
            found.setdefault(call.block_id, []).append(reply)
    return found


@dataclass(frozen=True)
class Followed:
    """An attributed result whose stored categories are followed from their version on."""

    object_id: str
    order: tuple[int, int]
    path: tuple[int | str, ...]
    items: int


class Provenance(Deriver):
    """Derives the values of a window again, with notes on where each one came from."""

    def __init__(self, prefix: ProposalPrefix, followed: tuple[Followed, ...]):
        self.followed = followed
        self.labels: dict[int, tuple[Marked | Unknown, ...]] = {}  # stored categories by record
        self.replies = recorded_replies(prefix)
        super().__init__(prefix)

    def new_evaluator(self) -> Tracer:
        return Tracer(self.ledger.program, self.replies)

    def read_statement(self, facts: BlockFacts, statement: Statement, done: bool) -> None:
        self.evaluator.statement = statement.index
        if not done:
            self.evaluator.records.forget()
        super().read_statement(facts, statement, done)

    def read_block(self, facts: BlockFacts) -> None:
        super().read_block(facts)
        self.evaluator.namespaces[facts.id] = dict(self.names)

    def compare(self, value: Any, visible: Any) -> tuple[Any, Agreement]:
        found, outcome = Deriver.compare(value, visible)
        lost = isinstance(value, Unknown) and not isinstance(value, Pending)
        if lost or outcome is Agreement.DISAGREES:
            found = add_marks(recorded(visible), frozenset({UNKNOWN_ORIGIN}))
        return found, outcome

    def compare_settled(self, facts: BlockFacts, statement: Statement) -> set[str]:
        found = super().compare_settled(facts, statement)
        self.follow_results(facts, statement.end + 1)
        return found

    def compare_all(self, facts: BlockFacts, settled: set[str]) -> None:
        """Compare with a snapshot. A name first seen there has unknown origin."""
        new = {name for name in facts.names_after or {} if name not in self.names}
        super().compare_all(facts, settled)
        for name in new & set(self.names):  # nothing that was read has bound it
            self.names[name] = add_marks(self.names[name], frozenset({UNKNOWN_ORIGIN}))
        self.follow_results(facts, self.end_of(facts) + 1)
        for value in self.names.values():
            self.read_outcomes(value)

    def follow_results(self, facts: BlockFacts, position: int) -> None:
        """Note on every stored category of a followed result which record holds it."""
        for index, result in enumerate(self.followed):
            before = result.order[0] == facts.ordinal and result.order[1] < position
            if index in self.labels or not before:
                continue
            names = [
                name
                for name in self.names
                if self.object_of(name, facts, position) == result.object_id
            ]
            held = self.names[names[0]] if names else None
            if isinstance(held, list) and len(held) == result.items:
                found = [
                    replaced(item, result.path, frozenset({Stored(index, position)}))
                    for position, item in enumerate(held)
                ]
                if None not in [label for _, label in found]:
                    held[:] = [item for item, _ in found]
                    self.labels[index] = tuple(label for _, label in found)

    @staticmethod
    def read_outcomes(value: Any) -> None:
        """Outcomes that no derivation gave, such as `f(x) == y`, read from the snapshot."""
        for leaf in leaves(value) if isinstance(value, CONTAINERS) else (value,):
            if isinstance(leaf, Marked) and isinstance(leaf.value, bool):
                for mark in leaf.marks:
                    if isinstance(mark, Outcome) and mark.comparison.equal is None:
                        equal = isinstance(mark.comparison.node.ops[0], ast.Eq)
                        mark.comparison.equal = leaf.value is equal

    def is_visible(self, comparison: Comparison) -> bool:
        """Whether recorded output or a snapshot shows the outcome for its record."""
        facts = next(f for f in self.ledger.block_facts if f.id == comparison.block_id)
        if comparison.printed:
            shown = [self.ledger.event(event_id).raw for event_id in facts.evidence_ids]
            if any(raw.get("stdout") for raw in shown):
                return True
        return any(
            point.comparison is Agreement.AGREES
            for name in comparison.kept_in
            for point in self.points
            if point.name == name and point.block is facts
        )


def replaced(item: Any, path: tuple[int | str, ...], marks: Marks) -> tuple[Any, Any | None]:
    """An item with notes on the value at one place, and that value. None when it has none."""
    if not path:
        single = not isinstance(item, CONTAINERS)
        label = add_marks(item, marks) if single else None
        return (label if single else item), label
    try:
        inner, label = replaced(item[path[0]], path[1:], marks)
    except (LookupError, TypeError):
        return item, None
    if isinstance(item, dict):
        return {**item, path[0]: inner}, label
    items = list(item)
    items[path[0]] = inner
    return type(item)(items), label
