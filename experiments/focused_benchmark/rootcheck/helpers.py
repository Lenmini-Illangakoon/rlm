"""Calls to one-line helpers that the root wrote (owner ruling of 2026-12-26 on P0 §2.1).
Used from Step 3. A supported helper is read as its return expression with the
arguments in place. Its text is inspected, never run. Its name earns no trust.
"""

import ast
import copy
import inspect

from .names import (
    FRESH_LIBRARIES,
    FRESH_MEMBERS,
    FRESH_METHODS,
    FRESH_RESULTS,
    MUTATING_METHODS,
    SHALLOW_COPIES,
    VALUE,
    CallKind,
    Catalogue,
    MeaningKind,
    Meanings,
    Target,
    free_names,
)

OUTSIDE_LIMITS = "OtherFunctionCall"  # root-written code that the ruling does not cover
UNRESOLVED_HELPER = "HelperUnresolved"  # a fact the ruling needs is not established

# Calls that change nothing and depend on nothing but their arguments.
# Names with hidden inputs or effects are taken out.
HIDDEN_INPUT_OR_EFFECT = {"dump", "id", "load", "now", "print", "today", "utcnow"}
READ_ONLY_BUILTINS = {
    *(FRESH_RESULTS | SHALLOW_COPIES),
    *("dict", "enumerate", "max", "min", "sum", "zip"),
} - HIDDEN_INPUT_OR_EFFECT
READ_ONLY_METHODS = {
    name
    for name in FRESH_METHODS | {"copy", "get", "items", "keys", "values"}
    if not name.startswith("__")
} - (MUTATING_METHODS | HIDDEN_INPUT_OR_EFFECT)


def has_supported_form(node: ast.AST) -> bool:
    """A plain function whose body is one `return`, without mutable or computed defaults."""
    if type(node) is not ast.FunctionDef or node.decorator_list or len(node.body) != 1:
        return False
    defaults = [*node.args.defaults, *(item for item in node.args.kw_defaults if item)]
    return (
        isinstance(node.body[0], ast.Return)
        and node.body[0].value is not None
        and node.args.vararg is None
        and node.args.kwarg is None
        and all(isinstance(item, ast.Constant) for item in defaults)
    )


def signature(node: ast.FunctionDef) -> inspect.Signature:
    """The helper's parameters, used only to map the call's arguments."""
    arguments = node.args
    positional = [*arguments.posonlyargs, *arguments.args]
    missing: list[ast.expr | None] = [None] * (len(positional) - len(arguments.defaults))
    found = []
    for index, (item, default) in enumerate(
        zip(positional, [*missing, *arguments.defaults], strict=True)
    ):
        only = index < len(arguments.posonlyargs)
        kind = (
            inspect.Parameter.POSITIONAL_ONLY if only else inspect.Parameter.POSITIONAL_OR_KEYWORD
        )
        found.append((item.arg, kind, default))
    for item, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True):
        found.append((item.arg, inspect.Parameter.KEYWORD_ONLY, default))
    return inspect.Signature(
        [
            inspect.Parameter(
                name, kind, default=inspect.Parameter.empty if value is None else value
            )
            for name, kind, value in found
        ]
    )


def map_arguments(node: ast.FunctionDef, call: ast.Call) -> dict[str, ast.expr] | None:
    """The expression behind each parameter, or None when the mapping is not established."""
    names = [item.arg for item in call.keywords]
    if any(isinstance(item, ast.Starred) for item in call.args) or None in names:
        return None
    if len(set(names)) != len(names):
        return None
    try:
        bound = signature(node).bind(*call.args, **{item.arg: item.value for item in call.keywords})
    except TypeError:
        return None
    bound.apply_defaults()
    return dict(bound.arguments)


def name_problem(name: str, catalogue: Catalogue, block_id: str) -> str | None:
    """Whether a name the helper does not own is an established recognised library name."""
    space = catalogue.namespaces[block_id]
    meanings = catalogue.lookup(name, space.env)
    library = {MeaningKind.MODULE, MeaningKind.MEMBER}
    if meanings and not any(meaning.kind in library for meaning in meanings):
        return OUTSIDE_LIMITS
    if len(meanings) != 1 or space.established is None or catalogue.patched:
        return UNRESOLVED_HELPER
    (meaning,) = meanings
    if meaning.target.split(".")[0] not in catalogue.libraries:
        return OUTSIDE_LIMITS
    built_in = name not in space.env
    return None if built_in or name in space.established else UNRESOLVED_HELPER


def is_read_only(target: Target) -> bool:
    """Whether a call changes nothing and depends only on its inputs."""
    last = target.name.rsplit(".", 1)[-1]
    if target.kind is CallKind.BUILTIN:
        return target.name.removeprefix("builtins.") in READ_ONLY_BUILTINS
    if target.kind is CallKind.LIBRARY:
        fresh = target.name.split(".")[0] in FRESH_LIBRARIES or target.name in FRESH_MEMBERS
        return fresh and last not in HIDDEN_INPUT_OR_EFFECT
    return target.kind is CallKind.METHOD and target.name in READ_ONLY_METHODS


class Placed(ast.NodeTransformer):
    """Puts arguments in place of parameters and keeps the helper's own names apart."""

    def __init__(self, prefix: str, arguments: dict[str, ast.expr]):
        self.prefix, self.arguments = prefix, arguments

    def visit_Name(self, node: ast.Name) -> ast.expr:
        if node.id in self.arguments:
            return self.arguments[node.id]
        return ast.Name(id=f"{self.prefix}.{node.id}", ctx=node.ctx)


def place(
    definition_id: str, call: ast.Call, catalogue: Catalogue
) -> tuple[ast.expr, dict[str, Meanings]] | str:
    """The return expression at the call with meanings of its own names, or why not."""
    node, definition = catalogue.nodes[definition_id], catalogue.definitions[definition_id]
    if definition.owner is not None or not has_supported_form(node):
        return OUTSIDE_LIMITS
    body = node.body[0].value
    parameters = {item.arg for item in ast.walk(node.args) if isinstance(item, ast.arg)}
    outside = free_names(body) - parameters
    stored = {
        item.id
        for item in ast.walk(body)
        if isinstance(item, ast.Name) and not isinstance(item.ctx, ast.Load)
    }
    if stored & (parameters | outside):
        return OUTSIDE_LIMITS  # one name with two meanings
    problems = {name_problem(name, catalogue, definition.block_id) for name in outside}
    env = {**catalogue.namespaces[definition.block_id].env}
    env.update(dict.fromkeys(parameters | stored, VALUE))
    calls = [item for item in ast.walk(body) if isinstance(item, ast.Call)]
    if not problems - {None} and not all(
        is_read_only(target)
        for item in calls
        for target in catalogue.targets(item.func, env) | catalogue.callbacks(item, env)
    ):
        return OUTSIDE_LIMITS
    for reason in (OUTSIDE_LIMITS, UNRESOLVED_HELPER):
        if reason in problems:
            return reason
    arguments = map_arguments(node, call)
    if arguments is None:
        return UNRESOLVED_HELPER
    placed = Placed(definition_id, arguments).visit(copy.deepcopy(body))
    return placed, {f"{definition_id}.{name}": catalogue.lookup(name, env) for name in outside}
