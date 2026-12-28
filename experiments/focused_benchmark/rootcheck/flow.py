"""Where, inside the value of an expression, the content depends on one tracked category.

A place is a path into a value. An empty path means that the whole value depends on it. Only
the P0 §2.1 forms are followed exactly. Any other form that reads the category counts whole.
"""

import ast
from collections.abc import Callable, Iterable, Mapping
from enum import Enum

from .bindings import Scope
from .names import Catalogue


class Step(Enum):
    ITEM = "ITEM"  # any item of a list, tuple or set
    ENTRY = "ENTRY"  # any value of a dictionary, which going through its keys does not read


Place = tuple[int | str | Step, ...]
Places = frozenset[Place]
NOWHERE: Places = frozenset()
WHOLE: Places = frozenset({()})
MAX_DEPTH = 6  # deeper places count as the whole value

# These copy items in order, so their places stay separate.
COPIES = {"builtins.list", "builtins.reversed", "builtins.tuple"}


def whole_if(places: Iterable[Place]) -> Places:
    """The whole value if anything carries the category, else nothing."""
    return WHOLE if any(True for _ in places) else NOWHERE


def under(places: Places, *steps: int | str | Step) -> Places:
    """Places of a value once it is stored inside another one."""
    longer = ((*steps, *place) for place in places)
    return frozenset(place if len(place) <= MAX_DEPTH else () for place in longer)


def item(places: Places, key: int | str | None) -> Places:
    """Places inside `value[key]`. An unknown or negative position could be any."""
    known = key is not None and not (isinstance(key, int) and key < 0)
    return frozenset(
        place[1:]
        for place in places
        if not place or isinstance(place[0], Step) or not known or place[0] == key
    )


def elements(places: Places) -> Places:
    """Places inside one element when a value is gone through. A dictionary gives its keys."""
    return frozenset(
        place[1:]
        for place in places
        if not place or not (place[0] is Step.ENTRY or isinstance(place[0], str))
    )


class Flow:
    """Follows expressions of one block. `lookup` gives the places of a name's value."""

    def __init__(self, catalogue: Catalogue, scope: Scope):
        self.catalogue, self.scope = catalogue, scope
        self.bound = {site.name for site in scope.sites}

    def callee(self, node: ast.Call) -> str | None:
        """The one built-in behind a call, when the block never binds that name itself."""
        if not isinstance(node.func, ast.Name) or node.func.id in self.bound:
            return None
        targets = {target.name for target in self.catalogue.targets(node.func, self.scope.env)}
        return next(iter(targets)) if len(targets) == 1 else None

    def places(self, node: ast.AST | None, lookup: Callable[[str], Places]) -> Places:
        """Which places of an expression's value depend on the category."""
        match node:
            case None | ast.Constant():
                return NOWHERE
            case ast.Name():
                return lookup(node.id)
            case ast.Tuple() | ast.List() if not any(
                isinstance(part, ast.Starred) for part in node.elts
            ):
                parts = [under(self.places(p, lookup), i) for i, p in enumerate(node.elts)]
                return NOWHERE.union(*parts)
            case ast.Subscript() if not isinstance(node.slice, ast.Slice):
                key = node.slice.value if isinstance(node.slice, ast.Constant) else None
                known = key if isinstance(key, (int, str)) else None
                found = item(self.places(node.value, lookup), known)
                return found | whole_if(self.places(node.slice, lookup))
            case ast.Compare(ops=[ast.In() | ast.NotIn()]):
                searched = elements(self.places(node.comparators[0], lookup))
                return whole_if(searched | self.places(node.left, lookup))
            case ast.ListComp() | ast.GeneratorExp():
                return self.comprehension(node, lookup)
            case ast.Call():
                return self.call(node, lookup)
        return self.any_part(node, lookup)

    def any_part(self, node: ast.AST, lookup: Callable[[str], Places]) -> Places:
        """Any other form: the whole result depends on any dependent part."""
        parts = [self.places(child, lookup) for child in ast.iter_child_nodes(node)]
        return whole_if(NOWHERE.union(*parts))

    def call(self, node: ast.Call, lookup: Callable[[str], Places]) -> Places:
        """Follow exactly the few built-ins and `.get` that are understood."""
        name = self.callee(node)
        method = node.func.attr if isinstance(node.func, ast.Attribute) else None
        first = self.places(node.args[0], lookup) if node.args else NOWHERE
        if len(node.args) == 1 and not node.keywords:
            if name == "builtins.len":  # what is inside the items does not change the length
                return first & WHOLE
            if name in COPIES:
                return (first & WHOLE) | under(elements(first - WHOLE), Step.ITEM)
            if name == "builtins.enumerate":
                return (first & WHOLE) | under(elements(first - WHOLE), Step.ITEM, 1)
            if name in ("builtins.sorted", "builtins.set"):
                return whole_if(elements(first))
        if method == "get" and node.args and not node.keywords:
            others = [self.places(part, lookup) for part in node.args[1:]]
            entry = item(self.places(node.func.value, lookup), None)
            return entry.union(whole_if(first), *others)
        return self.any_part(node, lookup)

    def comprehension(
        self, node: ast.ListComp | ast.GeneratorExp, lookup: Callable[[str], Places]
    ) -> Places:
        local: dict[str, Places] = {}
        chosen = False  # whether the category decides how many items there are

        def inner(name: str) -> Places:
            return local[name] if name in local else lookup(name)

        for generator in node.generators:
            source = self.places(generator.iter, inner)
            local |= bound_places(generator.target, elements(source))
            chosen |= () in source or any(self.places(test, inner) for test in generator.ifs)
        return WHOLE if chosen else under(self.places(node.elt, inner), Step.ITEM)


def bound_places(target: ast.expr, places: Places) -> Mapping[str, Places]:
    """Places of each name that a target unpacks a value into."""
    if isinstance(target, ast.Name):
        return {target.id: places}
    found: dict[str, Places] = {}
    if isinstance(target, (ast.Tuple, ast.List)):
        for index, part in enumerate(target.elts):
            found |= bound_places(part, item(places, index))
    else:
        names = (child.id for child in ast.walk(target) if isinstance(child, ast.Name))
        found = {name: whole_if(places) for name in names}
    return found
