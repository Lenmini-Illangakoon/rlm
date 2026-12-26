"""List what a piece of root-written code binds, changes and calls.

The code is parsed, never executed. A site says what the text contains, not that it ran.
Only the forms in P0 §2.1 count as supported. Everything else is named as unsupported.
"""

import ast
import datetime
import re
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import StrEnum

from .names import (
    ANY_NAME,
    KNOWN_CALLS,
    OPAQUE,
    VALUE,
    CallKind,
    Catalogue,
    Environment,
    Meaning,
    MeaningKind,
    Meanings,
    Target,
)

# Method names that change a built-in container.
MUTATING_METHODS = {
    *("add", "append", "appendleft", "clear", "discard", "extend", "extendleft", "insert"),
    *("pop", "popitem", "popleft", "remove", "reverse", "rotate", "setdefault", "sort", "update"),
    *("difference_update", "intersection_update", "subtract", "symmetric_difference_update"),
}

# Known roles of recognised calls: does the result share an object with an argument?
FRESH_RESULTS = {
    *("abs", "all", "any", "bool", "chr", "float", "format", "frozenset", "hash", "id", "int"),
    *("isinstance", "len", "ord", "print", "range", "repr", "round", "set", "str", "type"),
}
SHALLOW_COPIES = {"list", "reversed", "sorted", "tuple"}
FRESH_LIBRARIES = {"datetime", "json", "math", "re", "textwrap"}
FRESH_MEMBERS = {"collections.Counter", "copy.deepcopy"}
FRESH_METHODS = {
    name
    for kind in (str, re.Match, re.Pattern, datetime.datetime, datetime.timedelta)
    for name in dir(kind)
}


ANSWER_KEYS = {"content", "ready"}  # the submission, the only subscript write in P0 §2.1


class SiteKind(StrEnum):
    ASSIGN = "ASSIGN"
    UNPACK = "UNPACK"
    AUGMENTED = "AUGMENTED"
    FOR_TARGET = "FOR_TARGET"
    IN_PLACE = "IN_PLACE"  # method call, subscript or attribute write
    OTHER = "OTHER"  # import, def, class, with, except, walrus, match, del or global


class Operation(StrEnum):
    """In-place changes that P0 §2.1 supports."""

    LIST_APPEND = "LIST_APPEND"
    GROUP_ADD = "GROUP_ADD"
    GROUP_APPEND = "GROUP_APPEND"
    ANSWER_WRITE = "ANSWER_WRITE"  # `answer["content"]` or `answer["ready"]`, the submission


class Container(StrEnum):
    LIST = "LIST"
    DICT = "DICT"
    GROUPED_SETS = "GROUPED_SETS"  # defaultdict(set)
    GROUPED_LISTS = "GROUPED_LISTS"  # defaultdict(list)


class Pattern(StrEnum):
    """The P0 §2.1 table, one member per row."""

    DIRECT_BINDING = "DIRECT_BINDING"
    REGEX_PARSE = "REGEX_PARSE"
    FOR_UNPACK = "FOR_UNPACK"
    CATEGORY_CALL = "CATEGORY_CALL"
    TRY_SKIP = "TRY_SKIP"
    LIST_APPEND = "LIST_APPEND"
    GROUPING = "GROUPING"
    MEMBERSHIP = "MEMBERSHIP"
    CONTINUE_FILTER = "CONTINUE_FILTER"
    GET_DEFAULT = "GET_DEFAULT"
    ALL_GENERATOR = "ALL_GENERATOR"
    DATE_PARSE = "DATE_PARSE"
    RANGE_LOOP = "RANGE_LOOP"
    FSTRING_LIST = "FSTRING_LIST"
    JOIN = "JOIN"


class Sharing(StrEnum):
    """How a new object may relate to the object behind an existing name."""

    SAME = "SAME"  # a direct binding, the only proven alias
    MAYBE_SAME = "MAYBE_SAME"
    PART = "PART"  # an element of the existing object, at `depth`
    HOLDS = "HOLDS"  # contains the existing object, at `depth`
    CONTENT = "CONTENT"  # a new container with the same elements
    ANY = "ANY"


@dataclass(frozen=True)
class Link:
    name: str
    sharing: Sharing
    depth: int | None = None
    block_id: str | None = None  # set when the name belongs to a function's defining block


@dataclass(frozen=True)
class Position:
    """Where something sits in a block, and what its execution depends on."""

    order: int
    statement: int  # enclosing top-level statement
    leaf: int  # enclosing simple statement or compound header
    needs: tuple[str, ...] | None  # names that must be non-empty, or None when conditional
    in_loop: bool
    optional: bool  # inside an expression that may be skipped
    path: tuple[int, ...] = ()  # enclosing branches and loop bodies, outermost first
    controls: tuple[str, ...] = ()  # names that decide whether this runs (v3.3 §6.1)
    control_calls: tuple[str, ...] = ()  # definitions called by those conditions


@dataclass(frozen=True)
class Site:
    name: str | None  # None when the changed object has no simple name
    kind: SiteKind
    at: Position
    reads: tuple[str, ...] = ()
    links: tuple[Link, ...] = ()
    operation: Operation | None = None
    depth: int | None = 0  # 0 changes the named object, 1 an element of it, None is unknown
    container: Container | None = None
    empty: bool = False  # bound to a new empty container
    key: str | None = None  # constant subscript key, needed to locate answer["ready"]
    unsupported: tuple[str, ...] = ()
    opaque: bool = False  # an unresolved call takes part


@dataclass(frozen=True)
class Call:
    targets: frozenset[Target]
    at: Position
    used: bool  # False when the result is discarded
    arguments: tuple[str, ...]  # names passed in, with those in the callee expression
    takes_data: bool  # an argument or receiver is more than a constant
    callbacks: frozenset[Target] = frozenset()  # functions passed as arguments


@dataclass
class Scope:
    """Everything found in one block or one function body."""

    sites: list[Site] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    references: set[Meaning] = field(default_factory=set)  # used as a value, not called
    attributes: set[str] = field(default_factory=set)
    patterns: set[Pattern] = field(default_factory=set)
    unsupported: list[str] = field(default_factory=list)
    env: dict[str, Meanings] = field(default_factory=dict)
    closures: dict[str, dict[str, Meanings]] = field(default_factory=dict)
    declared: set[str] = field(default_factory=set)  # global or nonlocal here
    answer_escapes: bool = False


def loaded_names(*nodes: ast.AST | None) -> tuple[str, ...]:
    names = {
        child.id
        for node in nodes
        if node is not None
        for child in ast.walk(node)
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)
    }
    return tuple(sorted(names))


def free_names(node: ast.AST, inner: frozenset[str] = frozenset()) -> set[str]:
    """Names an expression reads from outside, without its own comprehension variables."""
    if isinstance(node, ast.Name):
        return {node.id} - inner
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        first = free_names(node.generators[0].iter, inner)
        targets = [name for item in node.generators for name in ast.walk(item.target)]
        inner |= {name.id for name in targets if isinstance(name, ast.Name)}
        return first.union(*(free_names(child, inner) for child in ast.iter_child_nodes(node)))
    return set().union(*(free_names(child, inner) for child in ast.iter_child_nodes(node)))


def base_and_depth(node: ast.AST) -> tuple[str | None, int]:
    """`("x", 2)` for `x[k].y`, or no name when the chain does not start at one."""
    depth = 0
    while isinstance(node, (ast.Subscript, ast.Attribute, ast.Starred)):
        depth += not isinstance(node, ast.Starred)
        node = node.value
    return (node.id if isinstance(node, ast.Name) else None), depth


def is_empty(node: ast.expr) -> bool:
    if isinstance(node, ast.List):
        return not node.elts
    return isinstance(node, ast.Dict) and not node.keys


def skips_rest(node: ast.AST) -> bool:
    """Whether this can end the current iteration. An inner loop only ends its own."""
    if isinstance(node, (ast.Continue, ast.Break)):
        return True
    if isinstance(node, (ast.For, ast.AsyncFor, ast.While, ast.FunctionDef, ast.ClassDef)):
        return False
    return any(skips_rest(child) for child in ast.iter_child_nodes(node))


def is_group_unpack(node: ast.expr | None) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "groups"
    )


class Collector:
    def __init__(self, catalogue: Catalogue, env: Environment):
        self.catalogue = catalogue
        self.scope = Scope(env=dict(env))
        self.recording = True
        self.counter = 0
        self.at = Position(0, 0, 0, (), False, False)
        self.context: tuple[str, ...] = ()  # unsupported forms that govern this statement
        self.branches = 0

    # Recording

    def position(self) -> Position:
        self.counter += 1
        return replace(self.at, order=self.counter)

    def lookup(self, name: str) -> Meanings:
        return self.catalogue.lookup(name, self.scope.env)

    def bind(self, name: str, meanings: Meanings) -> None:
        env = self.scope.env
        env[name] = meanings if self.at.needs == () else meanings | self.lookup(name)
        for closure in self.scope.closures.values():  # a function sees later bindings too
            closure[name] = closure.get(name, frozenset()) | env[name]

    def add_site(self, name: str | None, kind: SiteKind, **details) -> None:
        position = self.position()
        if self.recording:
            self.scope.sites.append(Site(name=name, kind=kind, at=position, **details))

    @contextmanager
    def nested(
        self,
        loop: bool = False,
        needs: tuple[str, ...] | None = None,
        path: tuple[int, ...] | None = None,
    ) -> Iterator[None]:
        outer = self.at
        path = self.new_path() if path is None else path
        self.at = replace(outer, needs=needs, in_loop=outer.in_loop or loop, path=path)
        yield
        self.at = replace(outer, leaf=self.at.leaf)

    def new_path(self) -> tuple[int, ...]:
        self.branches += 1
        return (*self.at.path, self.branches)

    def controlled(self, test: ast.expr) -> Position:
        """The current position, with the inputs of a condition as control dependencies."""
        env = self.scope.env
        data = {name for name in free_names(test) if self.lookup(name) <= VALUE | OPAQUE}
        called = {
            target.name
            for child in ast.walk(test)
            if isinstance(child, ast.Call)
            for target in self.catalogue.targets(child.func, env)
            | self.catalogue.callbacks(child, env)
            if target.kind is CallKind.DEFINITION
        }
        return replace(
            self.at,
            controls=tuple(sorted({*self.at.controls, *data})),
            control_calls=tuple(sorted({*self.at.control_calls, *called})),
        )

    @contextmanager
    def optional(self) -> Iterator[None]:
        outer = self.at
        self.at = replace(outer, needs=None, optional=True)
        yield
        self.at = outer

    @contextmanager
    def governed(self, problems: list[str]) -> Iterator[None]:
        outer = self.context
        self.context = (*outer, *problems)
        yield
        self.context = outer

    # Object sharing

    def links(self, node: ast.expr | None) -> tuple[Link, ...]:
        """Which existing objects the result may share. An empty result is a new object."""
        match node:
            case None | ast.Constant() | ast.JoinedStr() | ast.Compare() | ast.UnaryOp():
                return ()
            case ast.Lambda():
                return ()
            case ast.Name():
                return (Link(node.id, Sharing.SAME, 0),)
            case ast.Tuple() | ast.List() | ast.Set():
                return self.held(node.elts)
            case ast.Dict():
                return self.held([item for item in (*node.keys, *node.values) if item])
            case ast.Subscript():
                name, depth = base_and_depth(node)
                if isinstance(node.value, ast.Name) and name:
                    if isinstance(node.slice, ast.Slice):
                        return (Link(name, Sharing.CONTENT),)
                    return (Link(name, Sharing.PART, depth),)
                return self.weaken(self.links(node.value))
            case ast.IfExp():
                return self.maybe((*self.links(node.body), *self.links(node.orelse)))
            case ast.BoolOp():
                return self.maybe([link for item in node.values for link in self.links(item)])
            case ast.BinOp():
                return self.copied((*self.links(node.left), *self.links(node.right)))
            case ast.ListComp() | ast.SetComp() | ast.GeneratorExp():
                sources = loaded_names(node) if self.links(node.elt) else ()
                return tuple(Link(name, Sharing.ANY) for name in sources)
            case ast.Call():
                return self.call_links(node)
        return tuple(Link(name, Sharing.ANY) for name in loaded_names(node))

    def held(self, nodes: list[ast.expr]) -> tuple[Link, ...]:
        return tuple(self.hold(link) for node in nodes for link in self.links(node))

    @staticmethod
    def hold(link: Link) -> Link:
        if link.sharing in (Sharing.SAME, Sharing.HOLDS) and link.depth is not None:
            return replace(link, sharing=Sharing.HOLDS, depth=link.depth + 1)
        return replace(link, sharing=Sharing.ANY, depth=None)

    @staticmethod
    def weaken(links: tuple[Link, ...]) -> tuple[Link, ...]:
        return tuple(replace(link, sharing=Sharing.ANY, depth=None) for link in links)

    @staticmethod
    def maybe(links) -> tuple[Link, ...]:
        return tuple(
            replace(link, sharing=Sharing.MAYBE_SAME) if link.sharing is Sharing.SAME else link
            for link in links
        )

    def copied(self, links: tuple[Link, ...]) -> tuple[Link, ...]:
        return tuple(
            Link(link.name, Sharing.CONTENT, block_id=link.block_id)
            if link.sharing in (Sharing.SAME, Sharing.CONTENT)
            else self.weaken((link,))[0]
            for link in links
        )

    def element(self, links: tuple[Link, ...], unpacked: bool) -> tuple[Link, ...]:
        """Links of a loop target, given the links of the iterable."""
        step = 2 if unpacked else 1
        return tuple(
            replace(link, sharing=Sharing.PART, depth=step)
            if link.sharing in (Sharing.SAME, Sharing.CONTENT)
            else self.weaken((link,))[0]
            for link in links
        )

    def call_links(self, node: ast.Call) -> tuple[Link, ...]:
        values = [*node.args, *(keyword.value for keyword in node.keywords)]
        arguments = tuple(link for value in values for link in self.links(value))
        receiver = node.func.value if isinstance(node.func, ast.Attribute) else None
        found: list[Link] = []
        for target in self.catalogue.targets(node.func, self.scope.env):
            short = target.name.removeprefix("builtins.")
            if target.kind is CallKind.HARNESS:
                continue
            if target.kind is CallKind.BUILTIN and short in FRESH_RESULTS:
                continue
            if target.kind is CallKind.BUILTIN and short in SHALLOW_COPIES:
                found += self.copied(arguments)
            elif target.kind is CallKind.LIBRARY and (
                target.name.split(".")[0] in FRESH_LIBRARIES or target.name in FRESH_MEMBERS
            ):
                continue
            elif target.name == "collections.defaultdict" and len(values) < 2:
                continue
            elif target.kind is CallKind.METHOD and target.name in FRESH_METHODS:
                continue
            elif target == Target(CallKind.METHOD, "get") and isinstance(receiver, ast.Name):
                default = [link for value in values[1:] for link in self.links(value)]
                found += (Link(receiver.id, Sharing.PART, 1), *self.maybe(default))
            elif target.kind is CallKind.DEFINITION:
                definition = self.catalogue.definitions[target.name]
                if definition.returns_category:
                    continue
                body = self.catalogue.nodes[target.name]
                found += [
                    Link(name, Sharing.ANY, block_id=definition.block_id)
                    for name in loaded_names(body)
                ]
                found += self.weaken((*arguments, *self.links(receiver)))
            else:
                found += self.weaken((*arguments, *self.links(receiver)))
        return tuple(dict.fromkeys(found))

    def container(self, node: ast.expr) -> Container | None:
        if isinstance(node, (ast.List, ast.ListComp)):
            return Container.LIST
        if isinstance(node, ast.Dict):
            return Container.DICT
        if not isinstance(node, ast.Call):
            return None
        names = {target.name for target in self.catalogue.targets(node.func, self.scope.env)}
        if names in ({"builtins.list"}, {"builtins.sorted"}):
            return Container.LIST
        if names == {"builtins.dict"}:
            return Container.DICT
        if names == {"collections.defaultdict"} and len(node.args) == 1:
            factory = self.catalogue.meaning(node.args[0], self.scope.env)
            if factory == {Meaning(MeaningKind.MEMBER, "builtins.set")}:
                return Container.GROUPED_SETS
            if factory == {Meaning(MeaningKind.MEMBER, "builtins.list")}:
                return Container.GROUPED_LISTS
        return None

    def filled_by(self, node: ast.expr) -> str | None:
        """A name that must be non-empty for a loop over this expression to run."""
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Call) and len(node.args) == 1:
            targets = self.catalogue.targets(node.func, self.scope.env)
            keeps = {"enumerate", "list", "reversed", "set", "sorted", "tuple"}
            if targets <= {Target(CallKind.BUILTIN, f"builtins.{name}") for name in keeps}:
                return self.filled_by(node.args[0])
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and not node.args:
            if node.func.attr in ("items", "keys", "values"):
                return self.filled_by(node.func.value)
        return None

    # Supported forms

    def problems(self, node: ast.expr | None, index: bool = False) -> list[str]:
        """Name each unsupported form in an expression and record the supported patterns."""
        seen, scope = self.scope.patterns, self.scope
        inner: list[ast.expr | None]
        found: list[str] = []
        match node:
            case None | ast.Constant() | ast.Name():
                return []
            case ast.Tuple() | ast.List() | ast.Set() | ast.BoolOp():
                inner = list(node.values if isinstance(node, ast.BoolOp) else node.elts)
            case ast.Dict():
                inner = [*node.keys, *node.values]
            case ast.Compare():
                if any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops):
                    seen.add(Pattern.MEMBERSHIP)
                inner = [node.left, *node.comparators]
            case ast.UnaryOp():
                inner = [node.operand]
            case ast.BinOp() if index:  # only as an index or a range bound
                return self.problems(node.left, True) + self.problems(node.right, True)
            case ast.Subscript() if isinstance(node.slice, ast.Slice):
                return ["Slice", *self.problems(node.value)]
            case ast.Subscript():
                return self.problems(node.value) + self.problems(node.slice, True)
            case ast.ListComp() if isinstance(node.elt, ast.JoinedStr):
                seen.add(Pattern.FSTRING_LIST)
                parts = [p.value for p in node.elt.values if isinstance(p, ast.FormattedValue)]
                return [p for part in parts for p in self.problems(part)] + self.generators(node)
            case ast.Call():
                return self.call_problems(node)
            case ast.Attribute():
                meanings = self.catalogue.meaning(node, scope.env)
                if all(m.kind is MeaningKind.MEMBER for m in meanings):
                    return []
                return ["Attribute", *self.problems(node.value)]
            case _:
                return [type(node).__name__]
        for item in inner:
            found += self.problems(item)
        return found

    def generators(self, node: ast.ListComp | ast.GeneratorExp) -> list[str]:
        found = []
        for generator in node.generators:
            found += self.problems(generator.iter)
            for test in generator.ifs:
                found += self.problems(test)
        return found

    def call_problems(self, node: ast.Call) -> list[str]:
        seen = self.scope.patterns
        targets = self.catalogue.targets(node.func, self.scope.env)
        callbacks = self.catalogue.callbacks(node, self.scope.env)
        found = [str(t.kind) for t in targets | callbacks if t.kind not in KNOWN_CALLS]
        names = {target.name for target in targets}
        values = [*node.args, *(keyword.value for keyword in node.keywords)]
        if isinstance(node.func, ast.Attribute):
            found += self.problems(node.func.value)
            if names == {"join"} and isinstance(node.func.value, ast.Constant):
                seen.add(Pattern.JOIN)
            if names == {"get"} and len(node.args) == 2:
                seen.add(Pattern.GET_DEFAULT)
        if any(name.startswith("re.") for name in names):
            seen.add(Pattern.REGEX_PARSE)
        if names & {"datetime.datetime.strptime", "datetime.date"}:
            seen.add(Pattern.DATE_PARSE)
        if names == {"collections.defaultdict"}:
            seen.add(Pattern.GROUPING)
        for target in targets | callbacks:
            if target.kind is CallKind.DEFINITION:
                if self.catalogue.definitions[target.name].returns_category:
                    seen.add(Pattern.CATEGORY_CALL)
                else:
                    found.append("OtherFunctionCall")
        if names == {"builtins.all"} and len(values) == 1:
            if isinstance(values[0], ast.GeneratorExp):
                seen.add(Pattern.ALL_GENERATOR)
                return found + self.problems(values[0].elt) + self.generators(values[0])
        for value in values:
            found += self.problems(value, names == {"builtins.range"})
        return found

    # Expressions

    def expression(self, node: ast.AST | None, used: bool = True) -> None:
        """Record calls, references and in-place changes in evaluation context."""
        if node is None:
            return
        if isinstance(node, ast.Lambda):
            self.close(node)
            self.scope.references |= self.catalogue.definition_of(node)
        elif isinstance(node, ast.Call):
            self.call(node, used)
        elif isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load):
                self.scope.references |= self.lookup(node.id)
        elif isinstance(node, ast.Attribute):
            self.scope.references |= self.catalogue.meaning(node, self.scope.env)
            self.scope.attributes.add(node.attr)
            self.expression(node.value)
            if node.attr in MUTATING_METHODS and isinstance(node.ctx, ast.Load):
                # `f = x.append` can change `x` later, wherever `f` is called.
                name, depth = base_and_depth(node.value)
                self.add_site(name, SiteKind.IN_PLACE, reads=loaded_names(node), depth=depth)
        elif isinstance(node, ast.NamedExpr):
            self.expression(node.value)
            self.add_site(node.target.id, SiteKind.OTHER, reads=loaded_names(node.value))
            self.bind(node.target.id, self.catalogue.meaning(node.value, self.scope.env))
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            self.comprehension(node)
        elif isinstance(node, (ast.BoolOp, ast.IfExp)):
            first = node.values[0] if isinstance(node, ast.BoolOp) else node.test
            self.expression(first)
            with self.optional():
                for child in ast.iter_child_nodes(node):
                    if child is not first:
                        self.expression(child)
        else:
            for child in ast.iter_child_nodes(node):
                self.expression(child)

    def comprehension(self, node: ast.expr) -> None:
        outer = dict(self.scope.env)
        with self.optional():
            for generator in node.generators:
                self.expression(generator.iter)
                meanings = self.catalogue.meaning(generator.iter, self.scope.env)
                for child in ast.walk(generator.target):
                    if isinstance(child, ast.Name):
                        self.scope.env[child.id] = OPAQUE if OPAQUE <= meanings else VALUE
                for test in generator.ifs:
                    self.expression(test)
            for child in ast.iter_child_nodes(node):
                if not isinstance(child, ast.comprehension):
                    self.expression(child)
        self.scope.env = outer

    def call(self, node: ast.Call, used: bool) -> None:
        targets = self.catalogue.targets(node.func, self.scope.env)
        values = [*node.args, *(keyword.value for keyword in node.keywords)]
        receiver = None
        if isinstance(node.func, ast.Attribute):
            kinds = {m.kind for m in self.catalogue.meaning(node.func.value, self.scope.env)}
            if not kinds <= {MeaningKind.MODULE, MeaningKind.MEMBER}:
                receiver = node.func.value
            self.expression(node.func.value)
        elif not isinstance(node.func, ast.Name):
            self.expression(node.func)
        for value in values:
            self.expression(value)
        position = self.position()
        if self.recording:
            passed = [value for value in (receiver, *values) if value is not None]
            self.scope.calls.append(
                Call(
                    targets=targets,
                    at=position,
                    used=used,
                    arguments=loaded_names(node.func, *passed),
                    callbacks=self.catalogue.callbacks(node, self.scope.env),
                    takes_data=any(
                        isinstance(child, (ast.Name, ast.Call))
                        for value in passed
                        for child in ast.walk(value)
                    ),
                )
            )
        if isinstance(node.func, ast.Attribute) and node.func.attr in MUTATING_METHODS:
            if receiver is not None:
                self.method_change(node, receiver, values)

    def method_change(self, node: ast.Call, receiver: ast.expr, values: list[ast.expr]) -> None:
        name, depth = base_and_depth(receiver)
        method, single = node.func.attr, len(node.args) == 1 and not node.keywords
        direct = isinstance(receiver, ast.Name)
        grouped = isinstance(receiver, ast.Subscript) and isinstance(receiver.value, ast.Name)
        operation = None
        if single and direct and method == "append":
            operation = Operation.LIST_APPEND
            self.scope.patterns.add(Pattern.LIST_APPEND)
        elif single and grouped and method in ("add", "append"):
            operation = Operation.GROUP_ADD if method == "add" else Operation.GROUP_APPEND
        links = self.held(values)
        if operation is None:
            links = self.weaken(links)
        elif grouped:
            links = tuple(self.hold(link) for link in links)
        self.add_site(
            name,
            SiteKind.IN_PLACE,
            reads=loaded_names(node),
            links=links,
            operation=operation,
            depth=depth,
            unsupported=self.site_problems([receiver, *values]) if operation else (),
            opaque=self.catalogue.is_opaque(node, self.scope.env),
        )

    def site_problems(self, nodes: list[ast.expr]) -> tuple[str, ...]:
        return (*self.context, *(p for node in nodes for p in self.problems(node)))

    # Statements

    def close(self, node: ast.AST) -> None:
        """Remember the names a function can see. Later bindings are added by `bind`."""
        self.scope.closures[self.catalogue.ids[node]] = dict(self.scope.env)

    def target(
        self,
        node: ast.expr,
        kind: SiteKind,
        value: ast.expr | None,
        links: tuple[Link, ...],
        meanings: Meanings,
        problems: tuple[str, ...],
    ) -> None:
        details = {"reads": loaded_names(value), "links": links, "unsupported": problems}
        details["opaque"] = OPAQUE <= meanings
        if isinstance(node, ast.Name):
            if kind is SiteKind.ASSIGN and value is not None:
                details |= {"container": self.container(value), "empty": is_empty(value)}
            self.add_site(node.id, kind, **details)
            self.bind(node.id, meanings)
        elif isinstance(node, (ast.Tuple, ast.List)):
            if kind is SiteKind.ASSIGN:
                kind, links = SiteKind.UNPACK, self.weaken(links)
                if is_group_unpack(value):
                    self.scope.patterns.add(Pattern.REGEX_PARSE)
                else:
                    problems = (*problems, "Unpack")
            elif any(not isinstance(element, ast.Name) for element in node.elts):
                links = self.weaken(links)
            for element in node.elts:
                self.target(element, kind, value, links, meanings, problems)
        elif isinstance(node, ast.Starred):
            self.target(node.value, kind, value, self.weaken(links), meanings, problems)
        else:
            self.expression(node.value)
            if isinstance(node, ast.Subscript):
                self.expression(node.slice)
            name, depth = base_and_depth(node)
            constant = isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant)
            key = node.slice.value if constant else None
            written = kind is SiteKind.ASSIGN and isinstance(node, ast.Subscript)
            supported = written and (name, depth) == ("answer", 1) and key in ANSWER_KEYS
            if written and not supported:
                self.note(["SubscriptWrite"])
            index = self.problems(node.slice, True) if supported else []
            for _ in range(depth):
                links = tuple(self.hold(link) for link in links)
            self.add_site(
                name,
                SiteKind.IN_PLACE,
                reads=tuple(sorted({*details["reads"], *loaded_names(node)})),
                links=links,
                operation=Operation.ANSWER_WRITE if supported else None,
                depth=max(depth - 1, 0),
                key=key if isinstance(key, str) else None,
                unsupported=(*problems, *index),
                opaque=details["opaque"],
            )

    def body(
        self,
        statements: list[ast.stmt],
        needs: tuple[str, ...] | None = None,
        loop: bool = False,
        path: tuple[int, ...] | None = None,
    ) -> None:
        """Visit nested statements, which may run zero or, in a loop, many times."""
        if loop and self.recording:
            self.recording = False  # a first pass finds names that a later line rebinds
            with self.nested(loop, None):
                for statement in statements:
                    self.visit(statement)
            self.recording = True
        outer = self.context
        with self.nested(loop, needs, path):
            for statement in statements:
                self.visit(statement)
                if skips_rest(statement):
                    # What follows runs only for items this statement did not skip.
                    if isinstance(statement, ast.If):
                        self.at = self.controlled(statement.test)
                    self.at = replace(self.at, needs=None)
                    self.context = (*self.context, *self.skip_problems(statement))
        self.context = outer

    def skip_problems(self, node: ast.stmt) -> list[str]:
        if isinstance(node, ast.If):
            return self.problems(node.test) + self.if_problems(node)
        if isinstance(node, ast.Try):
            return self.try_problems(node)
        return [] if isinstance(node, ast.Continue) else [type(node).__name__]

    def if_problems(self, node: ast.If) -> list[str]:
        """Accept the `if … continue` filter and an `if` whose whole body is supported.

        The second form is an owner ruling of 2026-12-26 on P0 §2.1. It has no else or elif and
        never leaves the enclosing statements, so what follows it does not depend on it.
        """
        if node.orelse:
            return ["If"]
        if len(node.body) == 1 and isinstance(node.body[0], ast.Continue):
            self.scope.patterns.add(Pattern.CONTINUE_FILTER)
            return []
        leaves = any(
            skips_rest(statement) or any(isinstance(n, ast.Return) for n in ast.walk(statement))
            for statement in node.body
        )
        return ["If"] if leaves or not self.supports(node.body) else []

    def supports(self, statements: list[ast.stmt]) -> bool:
        """Whether every statement is a supported operation, read apart from this scope."""
        trial = Collector(self.catalogue, self.scope.env)
        trial.body(statements)
        return not trial.scope.unsupported and all(
            not site.unsupported
            and site.kind is not SiteKind.OTHER
            and (site.kind is not SiteKind.IN_PLACE or site.operation is not None)
            for site in trial.scope.sites
        )

    def try_problems(self, node: ast.Try) -> list[str]:
        skips = all(
            len(handler.body) == 1 and isinstance(handler.body[0], ast.Continue)
            for handler in node.handlers
        )
        if skips and node.handlers and not node.orelse and not node.finalbody:
            self.scope.patterns.add(Pattern.TRY_SKIP)
            return []
        return ["Try"]

    def note(self, problems: list[str]) -> list[str]:
        if self.recording:
            self.scope.unsupported += problems
        return problems

    def visit(self, node: ast.stmt) -> None:
        if self.recording:
            self.at = replace(self.at, leaf=self.at.leaf + 1)
        match node:
            case ast.Assign() | ast.AnnAssign() if node.value is not None:
                self.assign(node)
            case ast.AugAssign():
                self.expression(node.value)
                self.note(["AugAssign"])
                meanings = self.catalogue.meaning(node.value, self.scope.env)
                problems = (*self.context, "AugAssign")
                self.target(
                    node.target,
                    SiteKind.AUGMENTED,
                    node.value,
                    self.weaken(self.links(node.value)),
                    meanings,
                    problems,
                )
            case ast.For() | ast.AsyncFor():
                self.loop(node)
            case ast.While():
                self.expression(node.test)
                with self.governed(self.note(["While"])):
                    self.body(node.body, loop=True)
                    self.body(node.orelse)
            case ast.If():
                self.expression(node.test)
                problems = self.note(self.problems(node.test) + self.if_problems(node))
                outer = self.at
                self.at = self.controlled(node.test)
                with self.governed(problems):
                    self.body(node.body)
                    self.body(node.orelse)
                self.at = replace(outer, leaf=self.at.leaf)
            case ast.Try() | ast.TryStar():
                problems = self.note(self.try_problems(node))
                with self.governed(problems):
                    # Past a skipping `try`, its body must have completed.
                    self.body(node.body, path=None if problems else self.at.path)
                    for handler in node.handlers:
                        self.expression(handler.type)
                        if handler.name:
                            self.other(handler.name, VALUE)
                        self.body(handler.body)
                    self.body(node.orelse)
                    self.body(node.finalbody)
            case ast.With() | ast.AsyncWith():
                for item in node.items:
                    self.expression(item.context_expr)
                    self.stored(item.optional_vars, item.context_expr)
                with self.governed(self.note(["With"])):
                    self.body(node.body)
            case ast.Match():
                self.expression(node.subject)
                with self.governed(self.note(["Match"])):
                    for case in node.cases:
                        self.stored(case.pattern, node.subject)
                        self.expression(case.guard)
                        self.body(case.body)
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                self.define(node)
            case ast.Import() | ast.ImportFrom():
                self.imports(node)
            case ast.Delete():
                self.note(["Delete"])
                for target in node.targets:
                    self.target(target, SiteKind.OTHER, None, (), VALUE, ("Delete",))
            case ast.Global() | ast.Nonlocal():
                self.scope.declared |= set(node.names)
            case ast.Expr():
                self.expression(node.value, used=False)
                self.note(self.problems(node.value))
            case ast.Pass() | ast.Continue() | ast.AnnAssign():
                pass
            case _:
                self.expression(node)
                if not isinstance(node, ast.Return):
                    self.note([type(node).__name__])

    def assign(self, node: ast.Assign | ast.AnnAssign) -> None:
        self.expression(node.value)
        found = self.note(self.problems(node.value))
        if not found:
            self.scope.patterns.add(Pattern.DIRECT_BINDING)
        links = self.links(node.value)
        meanings = self.catalogue.meaning(node.value, self.scope.env)
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        targets = sorted(targets, key=lambda target: not isinstance(target, ast.Name))
        direct = len(links) == 1 and links[0].sharing is Sharing.SAME
        for target in targets:
            self.target(
                target, SiteKind.ASSIGN, node.value, links, meanings, (*self.context, *found)
            )
            if target is targets[0] and not direct:
                # `a = b = value` binds one object twice, which is not a direct `b = a`.
                sharing = Sharing.MAYBE_SAME if isinstance(target, ast.Name) else Sharing.ANY
                names = [child.id for child in ast.walk(target) if isinstance(child, ast.Name)]
                links = (*links, *(Link(name, sharing) for name in names))

    def loop(self, node: ast.For | ast.AsyncFor) -> None:
        self.expression(node.iter)
        found = self.problems(node.iter)
        targets = (
            self.catalogue.targets(node.iter.func, self.scope.env)
            if isinstance(node.iter, ast.Call)
            else frozenset()
        )
        unpacked = isinstance(node.target, (ast.Tuple, ast.List))
        if targets == {Target(CallKind.BUILTIN, "builtins.range")}:
            self.scope.patterns.add(Pattern.RANGE_LOOP)
        elif unpacked:
            self.scope.patterns.add(Pattern.FOR_UNPACK)
        found += ["ForElse"] if node.orelse else []
        name = self.filled_by(node.iter)
        outer = self.at.needs
        needs = (*outer, name) if outer is not None and name is not None else None
        meanings = OPAQUE if self.catalogue.is_opaque(node.iter, self.scope.env) else VALUE
        links = self.element(self.links(node.iter), unpacked)
        with self.governed(self.note(found)):
            path = self.new_path()
            with self.nested(True, needs, path):
                self.target(
                    node.target, SiteKind.FOR_TARGET, node.iter, links, meanings, self.context
                )
            self.body(node.body, needs, loop=True, path=path)
            self.body(node.orelse)

    def define(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        for decorator in node.decorator_list:
            self.expression(decorator)
        if isinstance(node, ast.ClassDef):
            self.note(["ClassDef"])
            for base in (*node.bases, *(keyword.value for keyword in node.keywords)):
                self.expression(base)
            # Class-level names are visible neither outside the class nor inside its methods.
            scope, outer, sites = self.scope, dict(self.scope.env), len(self.scope.sites)
            closures, scope.closures = scope.closures, {}
            for statement in node.body:
                self.visit(statement)
            del scope.sites[sites:]
            kept = [item for item in node.body if not isinstance(item, ast.FunctionDef)]
            for name in loaded_names(*kept):  # a class attribute can share the object
                if self.lookup(name) <= VALUE | OPAQUE:
                    self.add_site(name, SiteKind.IN_PLACE, depth=None)
            scope.env = outer
            scope.closures = closures | {item: dict(outer) for item in scope.closures}
        else:
            for default in (*node.args.defaults, *node.args.kw_defaults):
                self.expression(default)
        decorated = bool(node.decorator_list) and not isinstance(node, ast.ClassDef)
        meaning = self.catalogue.definition_of(node)
        self.close(node)
        self.other(node.name, meaning | OPAQUE if self.unknown_decorator(node) else meaning)
        if decorated:
            self.note(["Decorator"])
        for child in ast.walk(node):
            if isinstance(child, ast.Global):
                with self.nested():
                    for name in child.names:
                        self.other(name, VALUE)

    def unknown_decorator(self, node: ast.FunctionDef | ast.ClassDef) -> bool:
        return any(
            target.kind not in KNOWN_CALLS
            for decorator in node.decorator_list
            for target in self.catalogue.targets(
                decorator.func if isinstance(decorator, ast.Call) else decorator, self.scope.env
            )
        )

    def imports(self, node: ast.Import | ast.ImportFrom) -> None:
        for alias in node.names:
            if isinstance(node, ast.Import):
                path = alias.name if alias.asname else alias.name.split(".")[0]
                self.other(alias.asname or path, frozenset({Meaning(MeaningKind.MODULE, path)}))
            elif alias.name == "*":
                self.star_import(node)
            else:
                module = "." * node.level + (node.module or "")
                member = Meaning(MeaningKind.MEMBER, f"{module}.{alias.name}")
                self.other(alias.asname or alias.name, frozenset({member}))

    def star_import(self, node: ast.ImportFrom) -> None:
        self.note(["StarImport"])
        names = self.catalogue.star_names("." * node.level + (node.module or ""))
        if names is None:  # any visible name may have been replaced
            self.add_site(None, SiteKind.OTHER)
            for name in self.scope.env:
                self.bind(name, self.scope.env[name] | OPAQUE)
            self.bind(ANY_NAME, OPAQUE)
            return
        for name in names:
            self.other(name, frozenset({Meaning(MeaningKind.MEMBER, f"{node.module}.{name}")}))

    def other(self, name: str, meanings: Meanings) -> None:
        self.add_site(name, SiteKind.OTHER)
        self.bind(name, meanings)

    def stored(self, node: ast.AST | None, source: ast.expr) -> None:
        if node is None:
            return
        meanings = OPAQUE if self.catalogue.is_opaque(source, self.scope.env) else VALUE
        for child in ast.walk(node):
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                self.other(child.id, meanings)
            elif isinstance(child, (ast.MatchAs, ast.MatchStar)) and child.name:
                self.other(child.name, meanings)
            elif isinstance(child, ast.MatchMapping) and child.rest:
                self.other(child.rest, meanings)


def answer_escapes(tree: ast.Module, sites: list[Site]) -> bool:
    """Whether a ready write could happen without a visible `answer["ready"] = ...` site."""
    subscripted = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Subscript)}
    loose = any(
        isinstance(n, ast.Name)
        and n.id == "answer"
        and isinstance(n.ctx, ast.Load)
        and id(n) not in subscripted
        for n in ast.walk(tree)
    )
    written = sum(
        isinstance(n, ast.Subscript)
        and isinstance(n.ctx, ast.Store)
        and base_and_depth(n)[0] == "answer"
        for n in ast.walk(tree)
    )
    visible = sum(site.name == "answer" and site.kind is SiteKind.IN_PLACE for site in sites)
    return loose or written > visible


def read_block(code: str, block_id: str, catalogue: Catalogue, env: Environment) -> Scope:
    """Read one block. Raise SyntaxError or ValueError when the text does not parse."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # parser warnings would quote private trace code
        tree = ast.parse(code)
    catalogue.add_block(block_id, tree)
    collector = Collector(catalogue, env)
    for index, statement in enumerate(tree.body):
        collector.at = replace(collector.at, statement=index)
        collector.visit(statement)
    scope = collector.scope
    scope.answer_escapes = answer_escapes(tree, scope.sites)
    return scope


def read_definition(definition_id: str, catalogue: Catalogue, closure: Environment) -> Scope:
    """Read one function body with the names of its defining block (local_repl.py:577)."""
    node, item = catalogue.nodes[definition_id], catalogue.definitions[definition_id]
    collector = Collector(catalogue, closure)
    arguments = node.args
    parameters = [
        *arguments.posonlyargs,
        *arguments.args,
        *arguments.kwonlyargs,
        *(extra for extra in (arguments.vararg, arguments.kwarg) if extra),
    ]
    for parameter in parameters:
        collector.scope.env[parameter.arg] = VALUE
    if parameters and any(
        isinstance(decorator, ast.Name) and decorator.id == "classmethod"
        for decorator in getattr(node, "decorator_list", ())
    ):
        owner = frozenset({Meaning(MeaningKind.DEFINITION, item.owner)})
        collector.scope.env[parameters[0].arg] = owner
    if isinstance(node, ast.Lambda):
        collector.expression(node.body)
    else:
        for statement in node.body:
            collector.visit(statement)
    return collector.scope
