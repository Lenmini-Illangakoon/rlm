"""Restricted evaluator for the P0 §2.1 operations, used to derive unobserved values (§2.4).
Step 4a. Recorded code is never executed or compiled; anything unlisted is refused.
The classifier is never replayed (P0 §8), so its result stays unknown.
"""

import ast
import builtins
import collections
import copy
import datetime
import json
import math
import operator
import re
import textwrap
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from .bindings import ANSWER_KEYS, is_group_unpack
from .helpers import READ_ONLY_METHODS, has_supported_form, is_read_only, name_problem, signature
from .marks import Marked, all_bare, bare
from .names import DefinitionKind
from .program import Program

# The step limit stops runaway loops.
STEP_LIMIT = 5_000_000  # evaluated nodes in one block
# Library calls are limited to these modules.
MODULES = {
    "builtins": builtins,
    "collections": collections,
    "copy": copy,
    "datetime": datetime,
    "json": json,
    "math": math,
    "re": re,
    "textwrap": textwrap,
}
# Results that depend on the interpreter, the machine or more than P0 §2.1 covers.
# Unrelated to the NOT_EVALUATED assessment state.
NOT_EVALUATED = {
    *("astimezone", "format", "format_map", "fromtimestamp", "hash", "isinstance"),
    *("purge", "timestamp", "type"),
}
# These give the same result whatever order a set has.
IGNORE_ORDER = {"all", "any", "bool", "frozenset", "len", "max", "min", "set", "sorted"}
KEEP_ITEMS = {  # these never look inside an item, or fail safely on an unknown one
    *IGNORE_ORDER,
    *("copy", "deepcopy", "dict", "enumerate", "get", "items", "keys", "list", "range"),
    *("reversed", "tuple", "values", "zip"),
}
PLAIN = (str, int, float, bool, type(None))
CONTAINERS = (list, tuple, dict, set, frozenset, defaultdict)
COMPARISONS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda left, right: left in right,
    ast.NotIn: lambda left, right: left not in right,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
}
# Arithmetic is allowed only in indexes and range bounds.
INDEX_ARITHMETIC = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}


class Unresolved(Exception):
    """The value cannot be told from the evidence."""


class Refused(Unresolved):
    """The operation is outside P0 §2.1 or the recognised calls."""


class RaisedInCode(Exception):
    """An exception that the recorded statement itself would have raised."""

    def __init__(self, error: Exception):
        super().__init__(type(error).__name__)
        self.error = error


class Disagrees(Exception):
    """A derived value differs from the recorded one."""


def refuse_unknown(*_: Any) -> Any:
    raise Unresolved("unknown value")


class Unknown:
    """One value that is not known. A later snapshot may show it."""

    def __init__(self) -> None:
        self.shown: list[Any] = []

    def __deepcopy__(self, memo: dict) -> "Unknown":
        return self  # copies wait for the same snapshot

    def reveal(self, found: Any) -> Any:
        """What stands in its place once a snapshot shows the value."""
        return found

    __eq__ = __ne__ = __lt__ = __le__ = __gt__ = __ge__ = refuse_unknown
    __hash__ = __bool__ = __iter__ = __len__ = __str__ = __repr__ = refuse_unknown
    __format__ = __contains__ = refuse_unknown


class Recorded(list):
    """A recorded sequence. The observer stores tuples and lists alike (observation.py:29)."""

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, (list, tuple)) or len(self) != len(other):
            return False
        if tuple(self) == tuple(other):
            raise Unresolved("a list and a tuple look the same in the record")
        return False

    def __ne__(self, other: object) -> bool:
        return not self == other

    def __lt__(self, other: Any) -> bool:
        return tuple(self) < tuple(other)

    def __gt__(self, other: Any) -> bool:
        return tuple(self) > tuple(other)

    def __hash__(self) -> int:
        return hash(tuple(self))  # only a tuple can have been hashed

    __le__ = __ge__ = __str__ = __repr__ = refuse_unknown


@dataclass(frozen=True)
class Library:
    """A library name, kept as a dotted path."""

    path: str


@dataclass(frozen=True)
class Function:
    """A root-written function, known only by its definition."""

    definition_id: str


@dataclass
class LoopRun:
    """What happened to each record of one loop."""

    records: int = 0
    skipped: list[int] = field(default_factory=list)  # ended by a caught exception
    filtered: list[int] = field(default_factory=list)  # ended by `if … continue`
    stored: list[tuple[list, int]] = field(default_factory=list)  # (list, record position)
    seen: dict[ast.expr, set[int]] = field(default_factory=dict)  # records that evaluated it


@dataclass
class Frame:
    """Local names of a comprehension or helper call."""

    names: dict[str, Any]
    outer: "Frame | None" = None
    block_id: str | None = None  # a helper sees the names of its defining block, then nothing


# Values


def walk(value: Any, seen: frozenset[int] = frozenset()) -> Iterator[Any]:
    """A value and every value inside its containers."""
    yield value
    if isinstance(value, CONTAINERS):
        if id(value) in seen:
            raise Unresolved("a container holds itself")
        seen |= {id(value)}
        items = [*value.keys(), *value.values()] if isinstance(value, dict) else value
        for item in items:
            yield from walk(item, seen)


def holds(values: Iterable[Any], kinds: type | tuple[type, ...]) -> bool:
    return any(isinstance(item, kinds) for value in values for item in walk(value))


def is_unordered(value: Any) -> bool:
    return isinstance(value, (set, frozenset)) and len(value) > 1


def is_marker(value: Any) -> bool:
    return isinstance(value, Mapping) and set(value) == {"unobserved"}


def recorded(value: Any) -> Any:
    """A snapshot value for evaluation. A mapping may lack keys that are not text."""
    if isinstance(value, tuple):
        return Recorded(recorded(item) for item in value)
    return Unknown() if isinstance(value, Mapping) else value


def merge(derived: Any, visible: Any) -> Any:
    """Check a derived value against a snapshot and fill in what only the snapshot shows."""
    if isinstance(derived, Marked):
        merge(derived.value, visible)
        return derived
    if isinstance(derived, Unknown):
        if derived.shown:
            return derived.reveal(merge(derived.shown[0], visible))
        found = recorded(visible)
        if not isinstance(found, Unknown):
            derived.shown.append(found)
        return derived.reveal(found)
    if is_marker(visible):
        exact = type(derived) in (*PLAIN, list, tuple, dict)
        if exact and visible["unobserved"] == "non-builtin value":
            raise Disagrees("the record shows another type")
        return derived
    if isinstance(visible, tuple):
        if type(derived) not in (list, tuple, Recorded) or len(derived) != len(visible):
            raise Disagrees("another length or type")
        items = [merge(a, b) for a, b in zip(derived, visible, strict=True)]
        if type(derived) is tuple:
            return tuple(items)
        derived[:] = items
        return derived
    if isinstance(visible, Mapping):
        texts = (
            {key for key in derived if type(bare(key)) is str} if type(derived) is dict else None
        )
        if texts != set(visible):
            raise Disagrees("another set of keys or type")
        for key in texts:
            derived[key] = merge(derived[key], visible[key])
        return derived
    if type(derived) is not type(visible) or derived != visible:
        raise Disagrees("another value")
    return derived


def plain(value: Any) -> Any:
    """An unchanging copy in the layout of a snapshot, with later findings filled in."""
    if isinstance(value, Unknown):
        return plain(value.shown[0]) if value.shown else value
    if isinstance(value, Marked):
        return value.value
    if isinstance(value, (list, tuple)):
        return tuple(plain(item) for item in value)
    if isinstance(value, dict):
        return {bare(key): plain(item) for key, item in value.items()}
    return frozenset(all_bare(value)) if isinstance(value, (set, frozenset)) else value


# Evaluation


class Evaluator:
    """Runs supported statements over known values. `names` is the REPL as far as it is known."""

    def __init__(self, program: Program):
        self.program, self.catalogue = program, program.catalogue
        self.names: dict[str, Any] = {}
        self.block_id = ""
        self.hidden = False  # unreadable code may have rebound any name
        self.steps = 0
        self.trying = 0
        self.active: list[tuple[LoopRun, int]] = []
        self.loops: dict[ast.For, LoopRun] = {}
        self.written: dict[str, Any] = {}  # the submission
        self.ran: set[ast.stmt] = set()  # simple statements, and loops that had a record

    def start_block(self, block_id: str) -> None:
        self.block_id, self.steps, self.written = block_id, 0, {}

    def run(self, statement: ast.stmt) -> None:
        """Run one top-level statement of the current block, or say why that is impossible."""
        self.trying, self.active, self.ran = 0, [], set()
        try:
            self.execute(statement)
        except RaisedInCode as error:
            raise Unresolved(f"would have raised {error}") from error
        except RecursionError as error:
            raise Unresolved("nested too deeply") from error

    def tick(self) -> None:
        self.steps += 1
        if self.steps > STEP_LIMIT:
            raise Unresolved("too many steps")

    def unknown(self) -> Unknown:
        """An unknown value. Refused inside a `try`, where the call might raise."""
        if self.trying:
            raise Unresolved("an unknown call may raise inside a try")
        return Unknown()

    # Statements

    def execute(self, node: ast.stmt) -> str | None:
        """Run a statement. Return how it ended the iteration, if it did."""
        self.tick()
        match node:
            case ast.Assign():
                self.assign(node.targets, node.value)
            case ast.AnnAssign() if node.value is not None:
                self.assign([node.target], node.value)
            case ast.Expr(value=ast.Call(func=ast.Attribute(attr="append" | "add"))):
                self.change(node.value)
            case ast.Expr():
                self.evaluate(node.value)
            case ast.For() if not node.orelse:
                self.loop(node)
            case ast.If() if not node.orelse:
                return self.body(node.body) if self.truth(node.test) else None
            case ast.Try() if not node.orelse and not node.finalbody:
                return self.attempt(node)
            case ast.Import() | ast.ImportFrom():
                self.imports(node)
            case ast.FunctionDef() if self.is_plain(node):
                self.names[node.name] = Function(self.catalogue.ids[node])
            case ast.Continue():
                return "filtered"
            case ast.Pass():
                pass
            case _:
                raise Refused(type(node).__name__)
        if not isinstance(node, ast.For):
            self.ran.add(node)
        return None

    @staticmethod
    def is_plain(node: ast.FunctionDef) -> bool:
        defaults = [*node.args.defaults, *(item for item in node.args.kw_defaults if item)]
        constant = all(isinstance(item, ast.Constant) for item in defaults)
        return constant and not node.decorator_list

    def body(self, statements: list[ast.stmt]) -> str | None:
        for statement in statements:
            ended = self.execute(statement)
            if ended is not None:
                return ended
        return None

    def assign(self, targets: list[ast.expr], value: ast.expr) -> None:
        self.bind(targets, value, self.evaluate(value))

    def bind(self, targets: list[ast.expr], value: ast.expr, found: Any) -> None:
        for target in targets:
            if isinstance(target, ast.Name):
                self.names[target.id] = found
            elif isinstance(target, ast.Tuple) and is_group_unpack(value):
                self.unpack(target, found)
            else:
                self.submit(target, found)

    def submit(self, target: ast.expr, value: Any) -> None:
        key = getattr(getattr(target, "slice", None), "value", None)
        name = getattr(getattr(target, "value", None), "id", None)
        if not isinstance(target, ast.Subscript) or name != "answer" or key not in ANSWER_KEYS:
            raise Refused("write to an unsupported target")
        self.written[key] = value

    def unpack(self, target: ast.expr, value: Any) -> None:
        if isinstance(target, ast.Name):
            self.names[target.id] = value
            return
        if isinstance(value, Unknown):
            raise Unresolved("unknown value")
        if not isinstance(target, (ast.Tuple, ast.List)) or not isinstance(value, (list, tuple)):
            raise Refused("unpacking")
        if any(isinstance(item, ast.Starred) for item in target.elts):
            raise Refused("starred target")
        if len(target.elts) != len(value):
            raise RaisedInCode(ValueError("unpacking"))
        for item, part in zip(target.elts, value, strict=True):
            self.unpack(item, part)

    def loop(self, node: ast.For) -> None:
        """Run a supported loop, noting which positions were skipped or filtered."""
        run = LoopRun()
        for position, item in enumerate(self.iterate(self.evaluate(node.iter))):
            self.tick()
            run.records = position + 1
            self.ran.add(node)
            self.active.append((run, position))
            self.unpack(node.target, item)
            self.entered(node, position)
            ended = self.body(node.body)
            if ended is not None:
                (run.skipped if ended == "skipped" else run.filtered).append(position)
            self.active.pop()
        if not self.active:
            self.loops[node] = run

    def entered(self, node: ast.For, position: int) -> None:
        """One iteration has bound its targets."""

    def attempt(self, node: ast.Try) -> str | None:
        """A `try` whose handlers only continue."""
        if any(len(h.body) != 1 or type(h.body[0]) is not ast.Continue for h in node.handlers):
            raise Refused("handler does more than continue")
        self.trying += 1
        try:
            return self.body(node.body)
        except RaisedInCode as raised:
            for handler in node.handlers:
                if isinstance(raised.error, self.caught(handler.type)):
                    return "skipped"
            raise
        finally:
            self.trying -= 1

    def caught(self, node: ast.expr | None) -> tuple[type, ...]:
        if node is None:
            return (BaseException,)
        types = []
        for item in node.elts if isinstance(node, ast.Tuple) else [node]:
            found = self.evaluate(item)
            kind = self.member(found.path) if isinstance(found, Library) else None
            if not isinstance(kind, type) or not issubclass(kind, BaseException):
                raise Unresolved("unknown exception type")
            types.append(kind)
        return tuple(types)

    def change(self, node: ast.Call) -> None:
        """`x.append(v)`, `groups[k].add(v)` or `groups[k].append(v)`."""
        method, receiver = node.func.attr, node.func.value
        grouped = isinstance(receiver, ast.Subscript) and isinstance(receiver.value, ast.Name)
        if len(node.args) != 1 or node.keywords or not (grouped or isinstance(receiver, ast.Name)):
            raise Refused("change")
        holder = self.evaluate(receiver.value if grouped else receiver)
        changed = self.evaluate(receiver) if grouped else holder
        if isinstance(holder, Unknown) or isinstance(changed, Unknown):
            raise Unresolved("change to an unknown object")
        accepted = (list, Recorded) if method == "append" else (set,)
        if type(changed) not in accepted or (grouped and type(holder) is not defaultdict):
            raise Refused("change to another type")
        if method == "add" and not grouped:
            raise Refused("change to a set outside a grouping")
        value = self.added(node, changed)
        if any(item is changed or item is holder for item in walk(value)):
            raise Unresolved("a container would hold itself")
        self.apply(getattr(changed, method), (value,))
        if self.active and not grouped:
            run, position = self.active[0]
            run.stored.append((changed, position))

    def added(self, node: ast.Call, changed: Any) -> Any:
        """The value that one append or add puts into a container."""
        return self.evaluate(node.args[0])

    def imports(self, node: ast.Import | ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name == "*" or getattr(node, "level", 0):
                raise Refused("import form")
            if isinstance(node, ast.Import):
                path = alias.name if alias.asname else alias.name.split(".")[0]
            else:
                path = f"{node.module}.{alias.name}"
            self.names[alias.asname or alias.name.split(".")[0]] = Library(path)

    # Names

    def lookup(self, name: str, frame: Frame | None) -> Any:
        while frame is not None:
            if name in frame.names:
                return frame.names[name]
            if frame.block_id is not None:
                return self.library_name(name, frame.block_id)
            frame = frame.outer
        if name in self.names:
            return self.names[name]
        if self.hidden or not hasattr(builtins, name):
            raise Unresolved("name without a known value")
        return Library(f"builtins.{name}")

    def library_name(self, name: str, block_id: str) -> Library:
        """A helper reads library names only, at the values its defining block gives them."""
        if block_id == self.block_id:
            found = self.lookup(name, None)
            if not isinstance(found, Library):
                raise Refused("helper reads another global")
            return found
        if name_problem(name, self.catalogue, block_id) is not None:
            raise Unresolved("helper name without an established library binding")
        (meaning,) = self.catalogue.lookup(name, self.catalogue.namespaces[block_id].env)
        return Library(meaning.target)

    def member(self, path: str) -> Any:
        first, *rest = path.split(".")
        if first not in self.catalogue.libraries or first not in MODULES:
            raise Refused("unrecognised library")
        found = MODULES[first]
        for name in rest:
            if name.startswith("_") or not hasattr(found, name):
                raise Refused("library member")
            found = getattr(found, name)
        return found

    # Expressions

    def truth(self, node: ast.expr, frame: Frame | None = None) -> bool:
        return bool(self.evaluate(node, frame))

    def evaluate(self, node: ast.expr, frame: Frame | None = None) -> Any:
        """Evaluate one supported expression; anything else is refused."""
        self.tick()
        if self.active:
            run, position = self.active[0]
            run.seen.setdefault(node, set()).add(position)
        match node:
            case ast.Constant():
                return node.value
            case ast.Name():
                return self.lookup(node.id, frame)
            case ast.Tuple():
                return tuple(self.items(node.elts, frame))
            case ast.List():
                return self.items(node.elts, frame)
            case ast.Set():
                return self.apply(set, (self.items(node.elts, frame),))
            case ast.Dict() if None not in node.keys:
                pairs = [
                    (self.evaluate(key, frame), self.evaluate(value, frame))
                    for key, value in zip(node.keys, node.values, strict=True)
                ]
                return self.apply(dict, (pairs,))
            case ast.BoolOp():
                return self.either(node, frame)
            case ast.UnaryOp(op=ast.Not()):
                return not self.truth(node.operand, frame)
            case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() | float())):
                return -node.operand.value
            case ast.Compare():
                return self.compare(node, frame)
            case ast.Subscript():
                return self.item(node, frame)
            case ast.Attribute():
                base = self.evaluate(node.value, frame)
                if not isinstance(base, Library):
                    raise Refused("attribute")
                return Library(f"{base.path}.{node.attr}")
            case ast.Call():
                return self.call(node, frame)
            case ast.ListComp(elt=ast.JoinedStr()):
                return [self.text(node.elt, inner) for inner in self.frames(node, frame)]
        raise Refused(type(node).__name__)

    def items(self, nodes: list[ast.expr], frame: Frame | None) -> list[Any]:
        return [self.evaluate(node, frame) for node in nodes]  # a starred item is refused

    def either(self, node: ast.BoolOp, frame: Frame | None) -> Any:
        stops = isinstance(node.op, ast.Or)
        for value in node.values:
            found = self.evaluate(value, frame)
            if bool(found) is stops:
                break
        return found

    def compare(self, node: ast.Compare, frame: Frame | None) -> bool:
        left = self.evaluate(node.left, frame)
        for op, comparator in zip(node.ops, node.comparators, strict=True):
            right = self.evaluate(comparator, frame)
            if isinstance(left, Unknown) or isinstance(right, Unknown):
                raise Unresolved("comparison with an unknown value")
            if isinstance(op, (ast.Is, ast.IsNot)) and left is not None and right is not None:
                raise Refused("identity of objects")
            if not self.apply(COMPARISONS[type(op)], (left, right)):
                return False
            left = right
        return True

    def item(self, node: ast.Subscript, frame: Frame | None) -> Any:
        base = self.evaluate(node.value, frame)
        index = self.index(node.slice, frame)
        if isinstance(base, Unknown) or isinstance(index, Unknown):
            raise Unresolved("item of an unknown value")
        if not isinstance(base, (str, list, tuple, dict, range, re.Match)):
            raise Refused("subscript")
        return self.apply(operator.getitem, (base, index))

    def index(self, node: ast.expr, frame: Frame | None) -> Any:
        """Arithmetic is supported only on whole numbers in an index or a range bound."""
        if not isinstance(node, ast.BinOp):
            return self.evaluate(node, frame)
        left, right = self.index(node.left, frame), self.index(node.right, frame)
        if type(node.op) not in INDEX_ARITHMETIC or type(left) is not int or type(right) is not int:
            raise Refused("arithmetic")
        return self.apply(INDEX_ARITHMETIC[type(node.op)], (left, right))

    def text(self, node: ast.JoinedStr, frame: Frame) -> str:
        found = []
        for part in node.values:
            if isinstance(part, ast.Constant):
                found.append(part.value)
                continue
            if part.conversion != -1 or part.format_spec is not None:
                raise Refused("format of a text")
            value = self.evaluate(part.value, frame)
            found.append(self.library("builtins.str", [value], {}))
        return "".join(found)

    def frames(
        self, node: ast.ListComp | ast.GeneratorExp, frame: Frame | None, depth: int = 0
    ) -> Iterator[Frame]:
        if depth == len(node.generators):
            yield Frame({}, frame)
            return
        generator = node.generators[depth]
        for value in self.iterate(self.evaluate(generator.iter, frame)):
            self.tick()
            names = self.targets(generator.target, value)
            inner = Frame(names, frame)
            if all(self.truth(test, inner) for test in generator.ifs):
                yield from self.frames(node, inner, depth + 1)

    def targets(self, node: ast.expr, value: Any) -> dict[str, Any]:
        """Names of a comprehension target, kept out of the REPL names."""
        outer, self.names = self.names, {}
        try:
            self.unpack(node, value)
            return self.names
        finally:
            self.names = outer

    def iterate(self, value: Any) -> Iterator[Any]:
        if isinstance(value, Unknown):
            raise Unresolved("loop over an unknown value")
        if is_unordered(value):
            raise Unresolved("a set has no recorded order")
        if not isinstance(value, (str, *CONTAINERS, range, Iterator)):
            raise Refused("loop over another type")
        return iter(value)

    # Calls

    def call(self, node: ast.Call, frame: Frame | None) -> Any:
        """Apply a supported call, without running recorded code."""
        method = None
        if isinstance(node.func, ast.Name):
            callee = self.lookup(node.func.id, frame)
        elif isinstance(node.func, ast.Attribute):
            callee, method = self.evaluate(node.func.value, frame), node.func.attr
            if isinstance(callee, Library):
                callee, method = Library(f"{callee.path}.{method}"), None
        else:
            raise Refused("callee")
        whole = callee == Library("builtins.all") and len(node.args) == 1 and not node.keywords
        if whole and isinstance(node.args[0], ast.GeneratorExp):
            test = node.args[0]
            return all(self.truth(test.elt, inner) for inner in self.frames(test, frame))
        bounds = callee == Library("builtins.range")
        arguments = [
            self.index(item, frame) if bounds else self.evaluate(item, frame) for item in node.args
        ]
        named = [(item.arg, self.evaluate(item.value, frame)) for item in node.keywords]
        if any(name is None for name, _ in named):
            raise Refused("unpacked arguments")
        if method is not None:
            return self.method(callee, method, arguments, dict(named))
        if isinstance(callee, Library):
            return self.library(callee.path, arguments, dict(named))
        if isinstance(callee, Function):
            return self.function(callee.definition_id, arguments, dict(named))
        raise Unresolved("call to an unknown function")

    def function(self, definition_id: str, arguments: list[Any], named: dict[str, Any]) -> Any:
        """A classifier call gives an unknown value; only one-line helpers are read."""
        definition = self.catalogue.definitions[definition_id]
        node = self.catalogue.nodes[definition_id]
        if definition.kind is DefinitionKind.FUNCTION and definition.returns_category:
            groups = holds([*self.names.values(), *arguments], defaultdict)
            if self.program.effects([definition_id]) or (
                groups and self.program.global_reads([definition_id])
            ):
                raise Unresolved("the call may change something")
            return self.unknown()  # the classifier is not replayed
        if definition.owner is not None or not has_supported_form(node):
            raise Refused("root-written function")
        try:
            bound = signature(node).bind(*arguments, **named)
        except TypeError as error:
            raise Unresolved("argument mapping") from error
        bound.apply_defaults()
        names = {
            name: value.value if isinstance(value, ast.Constant) else value
            for name, value in bound.arguments.items()
        }
        return self.evaluate(node.body[0].value, Frame(names, None, definition.block_id))

    def library(self, path: str, arguments: list[Any], named: dict[str, Any]) -> Any:
        """Apply one recognised, read-only library call to known values."""
        if self.catalogue.patched:
            raise Unresolved("library code may have been replaced")
        if path == "collections.defaultdict":
            factories = {Library("builtins.set"): set, Library("builtins.list"): list}
            if named or len(arguments) != 1 or not isinstance(arguments[0], Library):
                raise Refused("grouping")
            if arguments[0] not in factories:
                raise Refused("grouping")
            return defaultdict(factories[arguments[0]])
        last = path.rsplit(".", 1)[-1]
        if not is_read_only(self.catalogue.member_call(path)) or last in NOT_EVALUATED:
            raise Refused("library call")
        function = self.member(path)
        arguments = [self.argument(value) for value in arguments]
        named = {name: self.argument(value) for name, value in named.items()}
        if path == "builtins.range" and any(
            type(value) is int and abs(value) > STEP_LIMIT for value in arguments
        ):
            raise Unresolved("too many steps")
        self.check(last, [*arguments, *named.values()])
        return self.apply(function, arguments, named)

    def argument(self, value: Any) -> Any:
        """A value for a library call. Of library names, only constants such as `re.I`."""
        if isinstance(value, Function):
            raise Refused("function as an argument")
        if isinstance(value, Library):
            value = self.member(value.path)
            if not isinstance(value, (int, float, str)):
                raise Refused("library object as an argument")
        return value

    @staticmethod
    def check(name: str, values: list[Any]) -> None:
        """Refuse unknown or unordered inputs that could change the result."""
        if any(isinstance(value, Unknown) for value in values):
            raise Unresolved("unknown argument")
        if name not in IGNORE_ORDER and any(is_unordered(value) for value in values):
            raise Unresolved("a set has no recorded order")
        if name not in KEEP_ITEMS and any(
            isinstance(item, Unknown) or is_unordered(item)
            for value in values
            for item in walk(value)
        ):
            raise Unresolved("unknown value or order inside an argument")

    def method(self, value: Any, name: str, arguments: list[Any], named: dict[str, Any]) -> Any:
        if isinstance(value, Unknown):
            raise Unresolved("method of an unknown value")
        if value is None:
            raise RaisedInCode(AttributeError(name))
        kinds = (str, list, tuple, dict, re.Match, re.Pattern)
        dates = (datetime.date, datetime.time, datetime.timedelta)
        supported = isinstance(value, (*kinds, *dates)) and name in READ_ONLY_METHODS
        if not supported or name in NOT_EVALUATED or not hasattr(value, name):
            raise Refused("method")
        arguments = [self.argument(item) for item in arguments]
        named = {key: self.argument(item) for key, item in named.items()}
        # A default of `.get` is only passed on, so it may be a set.
        checked = arguments[:1] if name == "get" else [*arguments, *named.values()]
        self.check(name, checked)
        found = self.apply(getattr(value, name), arguments, named)
        if isinstance(value, Recorded) and name == "copy":
            return Recorded(found)
        return list(found) if name in ("items", "keys", "values") else found

    @staticmethod
    def apply(
        function: Callable[..., Any],
        arguments: Iterable[Any],
        named: Mapping[str, Any] | None = None,
    ) -> Any:
        """Apply one operation. An error counts as the code's own only for fully known values."""
        arguments, named = tuple(arguments), named or {}
        try:
            return function(*arguments, **named)
        except Unresolved:
            raise
        except (MemoryError, RecursionError) as error:
            raise Unresolved("too large") from error
        except Exception as error:
            if holds([*arguments, *named.values()], (Unknown, Recorded)):
                raise Unresolved("error on a partly known value") from error
            raise RaisedInCode(error) from error
