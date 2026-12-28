"""What names mean in root-written code, and which definitions a call can reach.
Step 2a (P0 §2.2 and §8). Recognition comes only from the settings file. A name may
have several meanings when its binding is conditional. An unknown one is never guessed.
"""

import ast
import builtins
import datetime
import importlib
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from .models import Policy

# local_repl.py:229-234 provides these. Settings decide which of them are recognised.
HARNESS_NAMES = {
    "SHOW_VARS",
    "llm_query",
    "llm_query_batched",
    "rlm_query",
    "rlm_query_batched",
}
# These can run or rebind code that the text does not show.
OPAQUE_BUILTINS = {
    "builtins.__import__",
    "builtins.compile",
    "builtins.eval",
    "builtins.exec",
    "builtins.globals",
    "builtins.locals",
    "builtins.vars",
}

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
# These give a new container holding the same elements.
SHALLOW_COPIES = {"list", "reversed", "sorted", "tuple"}
# Results from these share no object with their arguments.
FRESH_LIBRARIES = {"datetime", "json", "math", "re", "textwrap"}
FRESH_MEMBERS = {"collections.Counter", "copy.deepcopy"}
FRESH_METHODS = {
    name
    for kind in (str, re.Match, re.Pattern, datetime.datetime, datetime.timedelta)
    for name in dir(kind)
}


class MeaningKind(StrEnum):
    MODULE = "MODULE"  # An imported module.
    MEMBER = "MEMBER"  # Attribute of a module, built-ins included.
    HARNESS = "HARNESS"  # Name supplied by the REPL.
    DEFINITION = "DEFINITION"  # Visible root-written function or class.
    VALUE = "VALUE"  # Plain data.
    OPAQUE = "OPAQUE"  # Came from a call that could not be resolved.


@dataclass(frozen=True)
class Meaning:
    """One thing that a name can refer to."""

    kind: MeaningKind
    target: str = ""


# Catch-all meanings: some data, or the result of an unresolved call.
VALUE = frozenset({Meaning(MeaningKind.VALUE)})
OPAQUE = frozenset({Meaning(MeaningKind.OPAQUE)})
Meanings = frozenset[Meaning]
Environment = Mapping[str, Meanings]


@dataclass
class Namespace:
    """What the names of one block can mean while its code is read."""

    env: dict[str, Meanings] = field(default_factory=dict)
    # Names whose current binding is shown to have run. None when hidden code could rebind any.
    established: set[str] | None = None
    shared: set[str] = field(default_factory=set)  # declared global inside a function


class CallKind(StrEnum):
    """Where a call goes, which decides whether its behaviour is known."""

    BUILTIN = "BUILTIN"  # Recognised built-in.
    LIBRARY = "LIBRARY"  # Recognised library function.
    METHOD = "METHOD"  # Method of a built-in or recognised library type.
    HARNESS = "HARNESS"  # Recognised harness call.
    DEFINITION = "DEFINITION"  # Visible root-written code.
    OPAQUE_CODE = "OPAQUE_CODE"  # exec, eval and similar.
    UNRECOGNISED_LIBRARY = "UNRECOGNISED_LIBRARY"  # Library not in the settings.
    UNRECOGNISED_HARNESS = "UNRECOGNISED_HARNESS"  # Harness call not in the settings.
    UNRESOLVED = "UNRESOLVED"  # The callee cannot be identified.


# Where a recognised call takes a function: argument position, or None for keywords only.
CALLABLE_ARGUMENTS = {
    "builtins.filter": 0,
    "builtins.map": 0,
    "builtins.max": None,
    "builtins.min": None,
    "builtins.sorted": None,
    "collections.defaultdict": 0,
    "re.sub": 1,
    "re.subn": 1,
    "sort": None,
    "sub": 0,
    "subn": 0,
}
CALLABLE_KEYWORDS = {"key", "repl"}
ANY_NAME = "*"  # environment entry for names that an unknown star import may have bound

# Call kinds that count as resolved.
KNOWN_CALLS = {
    CallKind.BUILTIN,
    CallKind.LIBRARY,
    CallKind.METHOD,
    CallKind.HARNESS,
    CallKind.DEFINITION,
}


@dataclass(frozen=True)
class Target:
    """One possible callee."""

    kind: CallKind
    name: str = ""


class DefinitionKind(StrEnum):
    FUNCTION = "FUNCTION"  # def or async def.
    LAMBDA = "LAMBDA"  # A lambda expression.
    CLASS = "CLASS"  # A class.


@dataclass(frozen=True)
class Return:
    """One return statement of a function."""

    text: str | None  # the returned string constant, or None for any other result
    unconditional: bool  # a direct statement of the function body


@dataclass(frozen=True)
class Definition:
    """A visible definition is only a candidate. Execution and use are shown elsewhere."""

    id: str
    kind: DefinitionKind
    name: str | None
    block_id: str
    owner: str | None  # enclosing function or class
    returns: tuple[Return, ...]

    @property
    def returns_category(self) -> bool:
        """True when every return is a text constant and two or more differ."""
        texts = {item.text for item in self.returns}
        return None not in texts and len(texts) >= 2


DEFINITION_NODES = {
    ast.FunctionDef: DefinitionKind.FUNCTION,
    ast.AsyncFunctionDef: DefinitionKind.FUNCTION,
    ast.Lambda: DefinitionKind.LAMBDA,
    ast.ClassDef: DefinitionKind.CLASS,
}


def own_nodes(node: ast.AST) -> Iterator[ast.AST]:
    """Walk a definition's own body without entering nested definitions."""
    for child in ast.iter_child_nodes(node):
        yield child
        if type(child) not in DEFINITION_NODES:
            yield from own_nodes(child)


def free_names(node: ast.AST, inner: frozenset[str] = frozenset()) -> set[str]:
    """Names an expression reads from outside, without its own comprehension variables."""
    if isinstance(node, ast.Name):
        return {node.id} - inner
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        first = free_names(node.generators[0].iter, inner)
        targets = [name for item in node.generators for name in ast.walk(item.target)]
        inner |= {name.id for name in targets if isinstance(name, ast.Name)}
        return first.union(*(free_names(child, inner) for child in ast.iter_child_nodes(node)))
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return set()  # a nested definition is read on its own
    if isinstance(node, ast.Lambda):
        inner |= {child.arg for child in ast.walk(node.args) if isinstance(child, ast.arg)}
    return set().union(*(free_names(child, inner) for child in ast.iter_child_nodes(node)))


def read_returns(node: ast.AST) -> tuple[Return, ...]:
    """Each return with its text constant, if it has one."""

    def text(value: ast.expr | None) -> str | None:
        constant = isinstance(value, ast.Constant) and isinstance(value.value, str)
        return value.value if constant else None

    if isinstance(node, ast.Lambda):
        return (Return(text(node.body), True),)
    if isinstance(node, ast.ClassDef):
        return ()
    return tuple(
        Return(text(child.value), child in node.body)
        for child in own_nodes(node)
        if isinstance(child, ast.Return)
    )


class Catalogue:
    """Every visible definition so far, and the rules that resolve a call."""

    def __init__(self, policy: Policy):
        self.libraries = set(policy.recognised_libraries)
        self.harness = set(policy.recognised_harness_calls)
        self.definitions: dict[str, Definition] = {}
        self.nodes: dict[str, ast.AST] = {}
        self.ids: dict[ast.AST, str] = {}
        self.methods: dict[str, list[str]] = {}
        self.namespaces: dict[str, Namespace] = {}  # by block, live while a block is read
        self.patched = False  # code writes to an imported name's or a function's attributes
        self.library_methods = {
            name
            for library in policy.recognised_libraries
            for value in vars(importlib.import_module(library)).values()
            if isinstance(value, type)
            for name in dir(value)
        }

    def add_block(self, block_id: str, tree: ast.Module) -> None:
        """Register every definition of a block, with its owner."""
        count = 0

        def visit(node: ast.AST, owner: str | None) -> None:
            nonlocal count
            for child in ast.iter_child_nodes(node):
                kind = DEFINITION_NODES.get(type(child))
                if kind is None:
                    visit(child, owner)
                    continue
                count += 1
                item = Definition(
                    id=f"{block_id}:d{count}",
                    kind=kind,
                    name=getattr(child, "name", None),
                    block_id=block_id,
                    owner=owner,
                    returns=read_returns(child),
                )
                self.definitions[item.id] = item
                self.nodes[item.id] = child
                self.ids[child] = item.id
                if owner and self.definitions[owner].kind is DefinitionKind.CLASS and item.name:
                    self.methods.setdefault(item.name, []).append(item.id)
                visit(child, item.id)

        visit(tree, None)

    def definition_of(self, node: ast.AST) -> Meanings:
        return frozenset({Meaning(MeaningKind.DEFINITION, self.ids[node])})

    def lookup(self, name: str, env: Environment) -> Meanings:
        """Possible meanings of a name, or an empty set when nothing is known."""
        if name in env:
            return env[name]
        unknown = env.get(ANY_NAME, frozenset())
        if name in HARNESS_NAMES:
            return unknown | {Meaning(MeaningKind.HARNESS, name)}
        if hasattr(builtins, name):
            return unknown | {Meaning(MeaningKind.MEMBER, f"builtins.{name}")}
        return unknown

    def star_names(self, module: str) -> list[str] | None:
        """Names bound by `from module import *`, or None for an unrecognised module."""
        if module not in self.libraries:
            return None
        loaded = importlib.import_module(module)
        public = [name for name in vars(loaded) if not name.startswith("_")]
        return list(getattr(loaded, "__all__", public))

    def member_call(self, path: str) -> Target:
        """Classify a dotted path against the recognised libraries."""
        if path in OPAQUE_BUILTINS:
            return Target(CallKind.OPAQUE_CODE, path)
        if path.split(".")[0] not in self.libraries:
            return Target(CallKind.UNRECOGNISED_LIBRARY, path)
        kind = CallKind.BUILTIN if path.startswith("builtins.") else CallKind.LIBRARY
        return Target(kind, path)

    def method_call(self, name: str) -> set[Target]:
        """A method name may be root-written, a library method or unknown."""
        found = {Target(CallKind.DEFINITION, item) for item in self.methods.get(name, ())}
        if name in self.library_methods:
            found.add(Target(CallKind.METHOD, name))
        return found or {Target(CallKind.UNRESOLVED, name)}

    def targets(self, func: ast.expr, env: Environment) -> frozenset[Target]:
        """Everything a callee expression could be. Unknown callees stay unresolved."""
        found: set[Target] = set()
        if isinstance(func, ast.Lambda):
            return frozenset({Target(CallKind.DEFINITION, self.ids[func])})
        if isinstance(func, ast.Name):
            for meaning in self.lookup(func.id, env):
                if meaning.kind is MeaningKind.MEMBER:
                    found.add(self.member_call(meaning.target))
                elif meaning.kind is MeaningKind.DEFINITION:
                    found.add(Target(CallKind.DEFINITION, meaning.target))
                elif meaning.kind is MeaningKind.HARNESS:
                    known = meaning.target in self.harness
                    kind = CallKind.HARNESS if known else CallKind.UNRECOGNISED_HARNESS
                    found.add(Target(kind, meaning.target))
                else:
                    found.add(Target(CallKind.UNRESOLVED, func.id))
        elif isinstance(func, ast.Attribute):
            for meaning in self.meaning(func.value, env):
                if meaning.kind in (MeaningKind.MODULE, MeaningKind.MEMBER):
                    found.add(self.member_call(f"{meaning.target}.{func.attr}"))
                elif meaning.kind is MeaningKind.DEFINITION:
                    methods = self.methods.get(func.attr, ())
                    found |= {Target(CallKind.DEFINITION, item) for item in methods}
                elif meaning.kind is MeaningKind.VALUE:
                    found |= self.method_call(func.attr)
                else:
                    found.add(Target(CallKind.UNRESOLVED, func.attr))
        return frozenset(found) or frozenset({Target(CallKind.UNRESOLVED)})

    def callbacks(self, node: ast.Call, env: Environment) -> frozenset[Target]:
        """Functions passed as arguments, and unknown values where a function is expected."""
        names = {target.name for target in self.targets(node.func, env)}
        positions = {CALLABLE_ARGUMENTS[name] for name in names if name in CALLABLE_ARGUMENTS}
        expected = [value for index, value in enumerate(node.args) if index in positions]
        if positions:
            expected += [item.value for item in node.keywords if item.arg in CALLABLE_KEYWORDS]
        callable_kinds = {MeaningKind.DEFINITION, MeaningKind.HARNESS, MeaningKind.MEMBER}
        found: set[Target] = set()
        for value in (*node.args, *(keyword.value for keyword in node.keywords)):
            if isinstance(value, (ast.Name, ast.Attribute, ast.Lambda)):
                if value in expected or any(
                    meaning.kind in callable_kinds for meaning in self.meaning(value, env)
                ):
                    found |= self.targets(value, env)
            elif value in expected and isinstance(value, (ast.BoolOp, ast.IfExp, ast.Subscript)):
                found.add(Target(CallKind.UNRESOLVED))
        return frozenset(found)

    def meaning(self, node: ast.expr, env: Environment) -> Meanings:
        """Possible meanings of an expression's result."""
        if isinstance(node, ast.Name):
            return self.lookup(node.id, env) or VALUE
        if isinstance(node, ast.Lambda):
            return self.definition_of(node)
        if isinstance(node, ast.IfExp):
            return self.meaning(node.body, env) | self.meaning(node.orelse, env)
        if isinstance(node, ast.BoolOp):
            return frozenset().union(*(self.meaning(value, env) for value in node.values))
        if isinstance(node, ast.Attribute):
            found = set()
            for meaning in self.meaning(node.value, env):
                if meaning.kind in (MeaningKind.MODULE, MeaningKind.MEMBER):
                    path = f"{meaning.target}.{node.attr}"
                    found.add(Meaning(MeaningKind.MEMBER, path))
                elif meaning.kind is MeaningKind.OPAQUE:
                    found.add(meaning)
                else:
                    methods = self.methods.get(node.attr, ())
                    found |= {Meaning(MeaningKind.DEFINITION, item) for item in methods} or VALUE
            return frozenset(found)
        return OPAQUE if self.is_opaque(node, env) else VALUE

    def is_opaque(self, node: ast.expr, env: Environment) -> bool:
        """Whether an unresolved call, now or earlier, takes part in this expression."""
        for child in (node, *own_nodes(node)):
            if isinstance(child, ast.Call) and any(
                target.kind not in KNOWN_CALLS
                for target in self.targets(child.func, env) | self.callbacks(child, env)
            ):
                return True
            if isinstance(child, ast.Name) and OPAQUE <= self.lookup(child.id, env):
                return True
        return False
