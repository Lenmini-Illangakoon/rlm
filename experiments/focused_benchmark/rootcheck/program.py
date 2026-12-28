"""The root's visible code as a whole: function bodies, reachable code and call effects.
Step 2a (P0 §2.2 and §2.5). Shows what could run or change, never what did run.
Unknown calls are assumed able to change what they are given.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from .bindings import (
    Call,
    Scope,
    Sharing,
    Site,
    SiteKind,
    loaded_names,
    read_block,
    read_definition,
)
from .models import Policy
from .names import (
    KNOWN_CALLS,
    MUTATING_METHODS,
    OPAQUE,
    VALUE,
    CallKind,
    Catalogue,
    Definition,
    DefinitionKind,
    Meanings,
    Target,
    free_names,
)

# Known built-ins that change an argument.
CHANGING_BUILTINS = {"builtins.delattr", "builtins.next", "builtins.setattr"}


def changes_arguments(target: Target) -> bool:
    """Whether a known call changes what it is given, such as `list.append(x, 1)`."""
    unbound = target.kind in (CallKind.BUILTIN, CallKind.LIBRARY)
    return target.name in CHANGING_BUILTINS or (
        unbound and target.name.rsplit(".", 1)[-1] in MUTATING_METHODS
    )


@dataclass(frozen=True)
class Effects:
    """What a call may change besides its own local objects."""

    arguments: bool = False
    names: frozenset[tuple[str, str]] = frozenset()  # (defining block, global name)

    def __bool__(self) -> bool:
        return self.arguments or bool(self.names)


class Program:
    """All readable blocks and function bodies, with what their calls may change."""

    def __init__(self, policy: Policy):
        self.catalogue = Catalogue(policy)
        self.blocks: dict[str, Scope] = {}
        self.bodies: dict[str, Scope] = {}

    def add_block(
        self, block_id: str, code: str, env: dict[str, Meanings], established: set[str]
    ) -> Scope:
        self.blocks[block_id] = read_block(code, block_id, self.catalogue, env, established)
        self.bodies.clear()  # a new class can add targets to a method call in an old body
        return self.blocks[block_id]

    def body(self, definition_id: str) -> Scope:
        """A function body, read with the names of the block that defined it."""
        if definition_id not in self.bodies:
            item = self.catalogue.definitions[definition_id]
            owner = item.owner
            while owner and self.catalogue.definitions[owner].kind is DefinitionKind.CLASS:
                owner = self.catalogue.definitions[owner].owner
            outer = self.body(owner) if owner else self.blocks[item.block_id]
            closure = outer.closures[definition_id]
            self.bodies[definition_id] = read_definition(definition_id, self.catalogue, closure)
        return self.bodies[definition_id]

    def used_definitions(self, scope: Scope, calls: Iterable[Call] | None = None) -> set[str]:
        """Definitions that a scope calls, passes on, or reaches through an attribute."""
        found = {
            target.name
            for call in (scope.calls if calls is None else calls)
            for target in call.targets | call.callbacks
            if target.kind is CallKind.DEFINITION
        }
        found |= {m.target for m in scope.references if m.target in self.catalogue.definitions}
        for name in scope.attributes:
            found.update(self.catalogue.methods.get(name, ()))
        return found

    def reachable(self, start: Iterable[str]) -> list[str]:
        """Every definition that could run once these are used. Classes add special methods."""
        found: dict[str, None] = {}
        waiting = sorted(start)
        while waiting:
            current = waiting.pop()
            if current in found:
                continue
            found[current] = None
            if self.catalogue.definitions[current].kind is DefinitionKind.CLASS:
                waiting += [
                    item.id
                    for item in self.catalogue.definitions.values()
                    if item.owner == current and (item.name or "").startswith("__")
                ]
            else:
                waiting += sorted(self.used_definitions(self.body(current)))
        return list(found)

    def effects(self, definition_ids: Iterable[str]) -> Effects:
        """What running these could change outside their own objects."""
        items = self.functions(definition_ids)
        # An unresolved call could run any function passed around as a value.
        if any(self.is_unresolved(call) for item in items for call in self.body(item).calls):
            items = self.functions([*items, *self.passed_around()])
        direct = [self.direct_effects(item) for item in items]
        names = {name for effects in direct for name in effects.names}
        arguments = any(effects.arguments for effects in direct)
        if arguments:  # one of these functions may have been given a global by another
            for item in items:
                given = {name for call in self.body(item).calls for name in call.arguments}
                names |= self.outer_names(item, given | set(self.defaults(item)))
        return Effects(arguments, frozenset(names))

    def functions(self, definition_ids: Iterable[str]) -> list[str]:
        """Everything reachable from these, with classes left out."""
        definitions = self.catalogue.definitions
        return [
            item
            for item in self.reachable(definition_ids)
            if definitions[item].kind is not DefinitionKind.CLASS
        ]

    def passed_around(self) -> set[str]:
        """Definitions used as values so far. An unresolved call could run any of them."""
        definitions = self.catalogue.definitions
        bodies = [
            self.body(item.id)
            for item in definitions.values()
            if item.kind is not DefinitionKind.CLASS and item.block_id in self.blocks
        ]
        scopes = [*self.blocks.values(), *bodies]
        return {m.target for scope in scopes for m in scope.references if m.target in definitions}

    def parameters(self, definition_id: str) -> list[str]:
        node = self.catalogue.nodes[definition_id]
        if self.catalogue.definitions[definition_id].kind is DefinitionKind.CLASS:
            return []
        arguments = node.args
        listed = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
        listed += [extra for extra in (arguments.vararg, arguments.kwarg) if extra]
        return [parameter.arg for parameter in listed]

    def defaults(self, definition_id: str) -> tuple[str, ...]:
        arguments = self.catalogue.nodes[definition_id].args
        return loaded_names(*arguments.defaults, *arguments.kw_defaults)

    def local_names(self, definition_id: str) -> set[str]:
        """Names the function binds itself, parameters included."""
        if self.catalogue.definitions[definition_id].kind is DefinitionKind.CLASS:
            return set()
        scope = self.body(definition_id)
        bound = {site.name for site in scope.sites if site.kind is not SiteKind.IN_PLACE}
        return {*self.parameters(definition_id), *(name for name in bound if name)} - scope.declared

    def enclosing_names(self, definition_id: str) -> set[str]:
        """Local names of every enclosing function."""
        owner, found = self.catalogue.definitions[definition_id].owner, set()
        while owner:
            found |= self.local_names(owner)
            owner = self.catalogue.definitions[owner].owner
        return found

    def outer_names(self, definition_id: str, names: Iterable[str]) -> set[tuple[str, str]]:
        """The given names that belong to the defining block."""
        inner = self.local_names(definition_id) | self.enclosing_names(definition_id)
        block_id = self.catalogue.definitions[definition_id].block_id
        return {(block_id, name) for name in names if name not in inner}

    def global_reads(self, definition_ids: Iterable[str]) -> set[tuple[str, str]]:
        """Data names these functions could read from their defining blocks."""
        found = set()
        for item in self.functions(definition_ids):
            node, env = self.catalogue.nodes[item], self.body(item).env
            body = node.body if isinstance(node.body, list) else [node.body]
            names = {name for statement in body for name in free_names(statement)}
            data = {n for n in names if self.catalogue.lookup(n, env) <= VALUE | OPAQUE}
            found |= self.outer_names(item, data)
        return found

    def own_objects(self, definition_id: str) -> dict[str, int | None]:
        """Local names that only ever hold new objects, with the depth of any outside object."""
        item, scope = self.catalogue.definitions[definition_id], self.body(definition_id)
        parameters = self.parameters(definition_id)
        links: dict[str, list[Site]] = {}
        for site in scope.sites:
            if site.name:
                links.setdefault(site.name, []).append(site)
        # A constructor changes the object it is building, which nothing else holds yet.
        own = {parameters[0]: 1} if item.name == "__init__" and parameters else {}
        for name in self.local_names(definition_id) - set(parameters):
            bound = [site for site in links[name] if site.kind is not SiteKind.IN_PLACE]
            if all(
                site.kind is SiteKind.ASSIGN
                and all(link.sharing is Sharing.HOLDS for link in site.links)
                for site in bound
            ):
                held = [link for site in links[name] for link in site.links]
                exact = all(link.sharing is Sharing.HOLDS and link.depth for link in held)
                depths = [link.depth or 1 for link in held]
                own[name] = (min(depths) if exact else 1) if held else None
        return own

    def direct_effects(self, definition_id: str) -> Effects:
        """Changes that one function body makes itself."""
        scope, own = self.body(definition_id), self.own_objects(definition_id)

        def stays_inside(site: Site) -> bool:
            if site.name not in own:
                return False
            limit = own[site.name]
            return limit is None or (site.depth is not None and site.depth < limit)

        changed: set[str | None] = {
            site.name
            for site in scope.sites
            if site.kind is SiteKind.IN_PLACE and not stays_inside(site)
        }
        for call in scope.calls:
            if self.is_unknown(call) or self.is_changing(call):
                changed.update(name for name in call.arguments if own.get(name, 0) is not None)
        changed |= scope.declared
        named = {name for name in changed if name}
        outer = self.outer_names(definition_id, named)
        return Effects(None in changed or len(outer) < len(named), frozenset(outer))

    def can_show(self, call: Call) -> bool:
        """Whether a call could write to the output, itself or through a root-written function."""
        silent = (CallKind.BUILTIN, CallKind.LIBRARY, CallKind.METHOD, CallKind.DEFINITION)
        targets = call.targets | call.callbacks
        written = {target.name for target in targets if target.kind is CallKind.DEFINITION}
        inner = [c for item in self.functions(written) for c in self.body(item).calls]
        return any(
            target.name == "builtins.print" or target.kind not in silent
            for item in (call, *inner)
            for target in item.targets | item.callbacks
        )

    @staticmethod
    def is_unknown(call: Call) -> bool:
        return any(t.kind not in KNOWN_CALLS for t in call.targets | call.callbacks)

    @staticmethod
    def is_unresolved(call: Call) -> bool:
        return any(t.kind is CallKind.UNRESOLVED for t in call.targets | call.callbacks)

    @staticmethod
    def is_changing(call: Call) -> bool:
        return any(changes_arguments(target) for target in call.targets | call.callbacks)

    def call_effects(self, call: Call) -> Effects:
        """Effects of a call, including functions passed to it as arguments."""
        used = call.targets | call.callbacks
        items = {target.name for target in used if target.kind is CallKind.DEFINITION}
        if self.is_unresolved(call):
            items |= self.passed_around()
        known = self.effects(items)
        given = self.is_unknown(call) or self.is_changing(call)
        return Effects(known.arguments or given, known.names)

    def definitions(self) -> tuple[Definition, ...]:
        return tuple(self.catalogue.definitions.values())
