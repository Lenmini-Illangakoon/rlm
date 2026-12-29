"""Whether a second judgement could expose an error of the first (P0 §5.2, Step 6).
v3.3 §6.3. Different syntax or names never show independence. A reused predicate is no
check. A helper is judged by its recorded prompt: it needs the original text and the
categories, without the disputed labels.
"""

import ast
import copy
import re
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import product
from typing import Any

from .bindings import is_empty
from .helpers import has_supported_form, map_arguments
from .names import CallKind, free_names
from .program import Program
from .provenance import ReplyPart

# Stands for the function's input, whatever it is called.
TEXT = "<input>"
# Shared text clean-up is allowed; it decides no category (P0 §5.2).
PREPROCESSING = {
    *("capitalize", "casefold", "lower", "lstrip", "rstrip", "strip", "swapcase", "title"),
    "upper",
}
# Calls whose code or behaviour can be read.
VISIBLE_CALLS = {CallKind.BUILTIN, CallKind.LIBRARY, CallKind.METHOD, CallKind.DEFINITION}
MAX_VARIANTS = 200  # of one predicate over listed keywords
MAX_DEPTH = 5  # of one-line functions inside each other
# Used to give equivalent comparisons one spelling.
SWAPPED = {ast.Gt: ast.Lt, ast.GtE: ast.LtE}
POSITIVE = {ast.NotIn: ast.In, ast.NotEq: ast.Eq, ast.IsNot: ast.Is}
Names = Mapping[str, tuple[ast.expr, ...]]


class Method(StrEnum):
    """How a second function relates to the classifier that made the disputed labels."""

    DIFFERENT_METHOD = "DIFFERENT_METHOD"  # Visible tests of its own.
    PRODUCER_REPEATED = "PRODUCER_REPEATED"  # It is the original, or calls it.
    PREDICATE_REUSED = "PREDICATE_REUSED"  # Also after renaming or rearranging.
    METHOD_NOT_VISIBLE = "METHOD_NOT_VISIBLE"  # Code or data cannot be read.


def words(text: str) -> str:
    """The words of a text, so that case, spacing and punctuation make no difference.

    For vocabulary only. Two source texts with the same words can be different texts.
    """
    found = " ".join(re.findall(r"[^\W_]+", text.casefold()))
    return f" {found} "


# Source texts


def content(text: str) -> str:
    """A source text without differences in case and spacing. Every symbol is kept."""
    return " ".join(text.lower().split())


# What can stand in front of a whole text: a list mark, a record number or a field delimiter.
OPENS = re.compile(
    r"(?:^\s*|^\s*[-*•]\s+|^[\W_]*(?:[^\W\d_]+\s*)?\d+\s*(?:[.):\]]+|[-–—])\s+"
    r"|^[\W_]*[^\W\d_][.)\]]\s+"
    r"|[|\t]\s*|:\s+|[-=]>\s*)$"
)
CLOSES = re.compile(r"[^\S\t]*(?:$|[|\t])")
# A quoted text ends at its quotes, where these signs separate it from its neighbours.
QUOTES = {'"': '"', "'": "'", "`": "`", "“": "”", "‘": "’"}
OPENS_QUOTE = re.compile(r"[\[{(,:|=]\s*$")
CLOSES_QUOTE = re.compile(r"\s*(?:$|[\]}),:|;])")


def stands_alone(before: str, after: str) -> bool:
    """Whether a text between these parts of a line is a whole one, and not part of a longer one."""
    quote = QUOTES.get(before[-1:])
    if quote is not None and after.startswith(quote):
        opened = before[:-1]
        starts = OPENS.search(opened) or OPENS_QUOTE.search(opened)
        return bool(starts and CLOSES_QUOTE.match(after[1:]))
    return bool(OPENS.search(before) and CLOSES.match(after))


def places(line: str, text: str) -> Iterator[tuple[str, str]]:
    """What stands before and after a source text, for each place where the line shows it whole."""
    line = line.lower()
    for start, end in spans(line, text.lower()):
        before, after = line[:start], line[end:]
        if stands_alone(before, after):
            yield before, after


def spans(line: str, text: str) -> Iterator[tuple[int, int]]:
    """Where the parts of a text stand in a line, with any space between them."""
    parts = text.split()
    if parts:
        spelled = r"\s+".join(map(re.escape, parts))
        yield from (found.span(1) for found in re.finditer(f"(?=({spelled}))", line))


def shows_text(line: str, text: str) -> bool:
    """Whether a line holds this source text as a whole, between known signs."""
    return content(text) in content(line) and any(True for _ in places(line, text))


@dataclass(frozen=True)
class Original:
    """The text of one record, with the texts of other records that could be mistaken for it.

    It finds the text for Question D and the message. It never shows which record was checked.
    """

    text: str
    alike: frozenset[str]  # other texts that differ only in case or spacing
    longer: frozenset[str]  # other texts that contain this one

    @classmethod
    def among(cls, text: str, records: Iterable[Collection[str]]) -> "Original":
        """Compare a text with the texts of all classified records. Equal texts may share a copy."""
        own = content(text)
        others = {item for texts in records if text not in texts for item in texts}
        near = {item: content(item) for item in others if own in content(item)}
        alike = frozenset(item for item, form in near.items() if form == own)
        return cls(text, alike, frozenset(near) - alike)

    def equals(self, value: str) -> bool:
        """Whether a value is this text. Case and spacing count when another record needs them."""
        return value == self.text or (not self.alike and content(value) == content(self.text))

    def shown_in(self, line: str) -> bool:
        """Whether a line shows this text at a place that no longer known text covers."""
        if not shows_text(line, self.text):
            return False
        bare = self.text.strip()
        if any(item.strip() == bare for item in self.alike):
            return False  # space at the ends cannot be told from the space around a text
        # Loaded text is read line by line, so a longer record can show only one of its lines.
        parts = [part for item in self.longer for part in item.lower().splitlines()]
        covered = [span for part in parts for span in spans(line.lower(), part)]
        for before, after in places(line, self.text):
            start, end = len(before), len(line.lower()) - len(after)
            exact = not self.alike or line[start:end] == bare
            if exact and not any(first <= start and end <= last for first, last in covered):
                return True
        return False


# What a function decides


@dataclass(frozen=True)
class Tests:
    """The questions a function asks about its input, without names, order or preprocessing."""

    predicates: frozenset[str]
    keywords: frozenset[str]
    visible: bool  # False when some of its code or data cannot be read


class TestReader:
    """Reads the tests of a function and of every root-written function it uses."""

    __test__ = False  # not a test case for pytest

    def __init__(self, program: Program, definition_id: str, ignored: frozenset[str] = frozenset()):
        self.program, self.catalogue = program, program.catalogue
        self.ignored = ignored  # keywords whose tests are no evidence of an own basis
        self.predicates: set[str] = set()
        self.keywords: set[str] = set()
        self.visible = True
        found = {}
        for item in program.functions([definition_id]):
            self.returned: dict[str, list[bool]] = {}  # whether each return rests on the content
            self.read_function(item)
            found[item] = self.returned
        self.returned = found[definition_id]

    def result(self) -> Tests:
        return Tests(frozenset(self.predicates), frozenset(self.keywords), self.visible)

    def read_function(self, definition_id: str) -> None:
        node, scope = self.catalogue.nodes[definition_id], self.program.body(definition_id)
        self.env = scope.env
        targets = {target for call in scope.calls for target in call.targets | call.callbacks}
        self.visible &= all(target.kind in VISIBLE_CALLS for target in targets)
        names: dict[str, tuple[ast.expr, ...]] = {
            name: (ast.Name(TEXT),) for name in self.program.parameters(definition_id)
        }
        block_id = self.catalogue.definitions[definition_id].block_id
        for _, name in sorted(self.program.global_reads([definition_id])):
            values = self.constant(block_id, name)
            self.visible &= values is not None
            names[name] = values or (ast.Name(name),)
        if isinstance(node.body, list):
            category = self.catalogue.definitions[definition_id].returns_category
            self.read_body(node.body, names, category, False)
        else:
            self.note(node.body, names)

    def constant(self, block_id: str, name: str) -> tuple[ast.expr, ...] | None:
        """The literals that top-level code ever binds to a name, or None when it does more."""
        found = []
        for scope in self.program.blocks.values():
            for site in scope.sites:
                if site.name == name:
                    value = getattr(site.at.node, "value", None)
                    if not isinstance(site.at.node, ast.Assign) or free_names(value):
                        return None
                    found.append(value)
        return tuple(found) or None

    def read_body(
        self,
        statements: list[ast.stmt],
        names: dict[str, tuple[ast.expr, ...]],
        category: bool,
        shown: bool,
    ) -> None:
        """`shown` is whether the conditions met so far include a positive test of the content."""
        for node in statements:
            for test in self.tests_in(node):
                self.note(test, names)
            match node:
                case ast.Assign(targets=[ast.Name(id=name)]):
                    names[name] = self.put_in(node.value, names)
                case ast.For(target=ast.Name(id=name)):
                    names[name] = self.items(node.iter, names)
                case ast.Return() if node.value is not None and not category:
                    self.note(node.value, names)
            if isinstance(node, ast.Return) and category:
                self.returned.setdefault(node.value.value, []).append(shown)
            test = node.test if isinstance(node, ast.If) else None
            for inner, outcome in (("body", True), ("orelse", False), ("finalbody", None)):
                known = test is not None and outcome is not None
                found = shown or (known and self.shows(test, names, outcome))
                self.read_body(getattr(node, inner, []), names, category, found)
            for handler in getattr(node, "handlers", []):
                self.read_body(handler.body, names, category, shown)
            if test is not None and not node.orelse and isinstance(node.body[-1], ast.Return):
                shown = shown or self.shows(test, names, False)

    def shows(self, node: ast.expr, names: Names, outcome: bool) -> bool:
        """Whether this outcome of a condition means that the input holds some listed content.

        `if t:` and `if "fern" not in t:` only repeat a fallback in other words.
        """
        match node:
            case ast.BoolOp():
                every = isinstance(node.op, ast.Or) is outcome
                return (all if every else any)(self.shows(p, names, outcome) for p in node.values)
            case ast.UnaryOp(op=ast.Not()):
                return self.shows(node.operand, names, not outcome)
            case ast.Call(func=ast.Name(id="bool"), args=[inner]):
                return self.shows(inner, names, outcome)
            case ast.Call(func=ast.Name(id="any"), args=[ast.GeneratorExp() as inner]):
                scope = dict(names)
                for generator in inner.generators:
                    if isinstance(generator.target, ast.Name):
                        scope[generator.target.id] = self.items(generator.iter, scope)
                return outcome and self.shows(inner.elt, scope, True)
            case ast.Compare(left=left, ops=[op], comparators=[ast.Constant(value=None)]):
                present = isinstance(op, (ast.IsNot, ast.NotEq))
                return self.shows(left, names, present is outcome)
            case ast.Name() if node.id in names:
                return all(self.shows(value, {}, outcome) for value in names[node.id])
            case ast.Compare(ops=[ast.NotIn() | ast.NotEq()]):
                outcome = not outcome
            case ast.Compare(ops=[ast.In() | ast.Eq()]) | ast.Call():
                pass
            case _:
                return False
        found = self.put_in(node, names)
        return outcome and all(names_content(value, self.ignored) for value in found)

    @staticmethod
    def tests_in(node: ast.stmt) -> Iterator[ast.expr]:
        """Every condition of one statement, without those of the statements inside it."""
        waiting: list[ast.AST] = [node]
        while waiting:
            current = waiting.pop()
            if isinstance(current, (ast.If, ast.While, ast.IfExp, ast.Assert)):
                yield current.test
            if isinstance(current, ast.comprehension):
                yield from current.ifs
            waiting += [
                child for child in ast.iter_child_nodes(current) if not isinstance(child, ast.stmt)
            ]

    def items(self, node: ast.expr, names: Names) -> tuple[ast.expr, ...]:
        """What a loop variable can stand for: listed literals, or else some part of the input."""
        found: list[ast.expr] = []
        for value in self.put_in(node, names):
            if not isinstance(value, (ast.List, ast.Tuple, ast.Set)):
                return (ast.Subscript(value, ast.Constant(0)),)
            found += value.elts
        return tuple(found)

    # Predicates

    def note(self, node: ast.expr, names: Names) -> None:
        for atom in self.atoms(node, names):
            if any(isinstance(n, ast.Name) and n.id == TEXT for n in ast.walk(atom)):
                self.predicates.add(ast.dump(atom))
                self.keywords |= {
                    keyword
                    for child in ast.walk(atom)
                    if isinstance(child, ast.Constant) and isinstance(child.value, str)
                    for keyword in keywords_of(child.value)
                }

    def atoms(self, node: ast.expr, names: Names) -> Iterator[ast.expr]:
        """The single questions of a condition, whatever joins or negates them."""
        match node:
            case ast.BoolOp():
                for part in node.values:
                    yield from self.atoms(part, names)
                return
            case ast.UnaryOp(op=ast.Not()):
                yield from self.atoms(node.operand, names)
                return
            case ast.Call(func=ast.Name(id="bool"), args=[inner]):
                yield from self.atoms(inner, names)
                return
            case ast.Call(func=ast.Name(id="any" | "all"), args=[inner]):
                yield from self.over_items(inner, names)
                return
            case ast.Compare() if len(node.ops) > 1:
                sides = [node.left, *node.comparators]
                for left, op, right in zip(sides, node.ops, sides[1:], strict=False):
                    yield from self.atoms(ast.Compare(left, [op], [right]), names)
                return
            case ast.Compare(ops=[ast.Is() | ast.IsNot()], comparators=[ast.Constant(value=None)]):
                yield from self.atoms(node.left, names)
                return
        for found in self.put_in(node, names):
            inner = isinstance(found, (ast.BoolOp, ast.UnaryOp))
            yield from self.atoms(found, {}) if inner else (ordered(found),)

    def over_items(self, node: ast.expr, names: Names) -> Iterator[ast.expr]:
        if isinstance(node, (ast.GeneratorExp, ast.ListComp)):
            inner = dict(names)
            for generator in node.generators:
                if isinstance(generator.target, ast.Name):
                    inner[generator.target.id] = self.items(generator.iter, inner)
                for test in generator.ifs:
                    yield from self.atoms(test, inner)
            yield from self.atoms(node.elt, inner)
        else:
            for value in self.put_in(node, names):
                parts = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
                for part in parts:
                    yield from self.atoms(part, {})

    def put_in(self, node: ast.expr, names: Names, depth: int = 0) -> tuple[ast.expr, ...]:
        """The expression with every local name replaced by what it stands for."""
        used = sorted(name for name in free_names(node) if name in names)
        variants = list(product(*(names[name] for name in used)))
        if len(variants) > MAX_VARIANTS or depth > MAX_DEPTH:
            self.visible = False
            return (ast.Name(TEXT),)
        found = []
        for values in variants:
            chosen = dict(zip(used, values, strict=True))
            found.append(Simple(self, chosen, depth).visit(copy.deepcopy(node)))
        return tuple({ast.dump(item): item for item in found}.values())


class Simple(ast.NodeTransformer):
    """Puts values in place of names and drops shared preprocessing of the input."""

    def __init__(self, reader: TestReader, names: Mapping[str, ast.expr], depth: int):
        self.reader, self.names, self.depth = reader, names, depth

    def visit_Name(self, node: ast.Name) -> ast.expr:
        return copy.deepcopy(self.names.get(node.id, ast.Name(node.id)))

    def visit_Call(self, node: ast.Call) -> ast.expr:
        function = node.func
        if isinstance(function, ast.Attribute) and function.attr in PREPROCESSING:
            return self.visit(function.value)
        if isinstance(function, ast.Name):
            if function.id == "str" and len(node.args) == 1:
                return self.visit(node.args[0])
            targets = self.reader.catalogue.targets(function, self.reader.env)
            written = [t.name for t in targets if t.kind is CallKind.DEFINITION]
            if len(written) == len(targets) == 1:
                return self.written_call(node, written[0])
        return self.generic_visit(node)

    def written_call(self, node: ast.Call, definition_id: str) -> ast.expr:
        """A one-line function stands for what it returns. Any other keeps its identity."""
        body = self.reader.catalogue.nodes[definition_id]
        arguments = map_arguments(body, node) if has_supported_form(body) else None
        if arguments is None or self.depth >= MAX_DEPTH:
            values = [self.visit(item) for item in node.args]
            return ast.Call(ast.Name(definition_id), values, [])
        given = {name: self.visit(value) for name, value in arguments.items()}
        return Simple(self.reader, given, self.depth + 1).visit(copy.deepcopy(body.body[0].value))


def names_content(node: ast.expr, ignored: frozenset[str] = frozenset()) -> bool:
    """Whether a test looks for particular words in the input, and not for just any text."""
    nodes = list(ast.walk(node))
    texts = [n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    if any(keywords_of(text) & ignored for text in texts):
        return False
    return any(isinstance(n, ast.Name) and n.id == TEXT for n in nodes) and any(
        "(?!" not in text and "(?<!" not in text and specific(re.sub(r"\[\^[^\]]*\]", " ", text))
        for text in texts
    )


def ordered(node: ast.expr) -> ast.expr:
    """One spelling for a comparison that can be written in several ways."""
    if not isinstance(node, ast.Compare) or len(node.ops) != 1:
        return node
    left, op, right = node.left, type(node.ops[0]), node.comparators[0]
    if op in SWAPPED:
        left, op, right = right, SWAPPED[op], left
    op = POSITIVE.get(op, op)
    if op is ast.Eq:
        left, right = sorted((left, right), key=ast.dump)
    return ast.Compare(left, [op()], [right])


def specific(text: str) -> set[str]:
    """The words a test looks for, also inside a pattern. Escapes such as `\\b` hold none."""
    found = set()
    rest = re.sub(r"\\.", " ", text)
    for letters in re.findall(r"\[\^?([^\]]*)\]", rest):
        if "-" not in letters:
            found |= {letter.casefold() for letter in letters if letter.strip()}
    rest = re.sub(r"\[[^\]]*\]|\(\?[^\s\w]", " ", rest)
    found |= {words(part).strip() for part in re.split(r"[^\w\s'’]+", rest)}
    return found - {""}


def keywords_of(text: str) -> set[str]:
    """The telling words of a text test, or the whole text if it has none."""
    return specific(text) or ({text} if text.strip() else set())


def tests_of(program: Program, definition_id: str) -> Tests:
    return TestReader(program, definition_id).result()


LENGTH = ast.Call(ast.Name("len"), [ast.Name(TEXT)], [])
# Whether there is a text at all. Such a guard prepares a judgement and decides no category.
GUARDS = {
    ast.dump(ordered(node))
    for node in (
        ast.Name(TEXT),
        LENGTH,
        ast.Compare(LENGTH, [ast.Eq()], [ast.Constant(0)]),
        ast.Compare(LENGTH, [ast.Gt()], [ast.Constant(0)]),
        ast.Compare(ast.Name(TEXT), [ast.Eq()], [ast.Constant("")]),
    )
}


def relation(program: Program, original: str, second: str) -> Method:
    """How the second function relates to the classifier, leaving shared words aside.
    Sharing only keywords is judged separately: it is another method only if the
    judgement rests on words that the classifier does not test.
    """
    # A repeated classifier cannot independently verify itself.
    if original in program.reachable([second]):
        return Method.PRODUCER_REPEATED
    first, other = tests_of(program, original), tests_of(program, second)
    if first.predicates & other.predicates - GUARDS:
        return Method.PREDICATE_REUSED
    if not (first.visible and other.visible and other.predicates):
        return Method.METHOD_NOT_VISIBLE
    return Method.DIFFERENT_METHOD


def shared_keywords(first: Iterable[str], second: Iterable[str]) -> frozenset[str]:
    """Keywords of the second function that the first one tests too.

    Whole words are compared, also inside a longer term, and never parts of words.
    """
    known = [(text, words(text)) for text in first]

    def within(one: str, other: str) -> bool:
        return bool(one.strip()) and one in other

    return frozenset(
        text
        for text in second
        for other, form in known
        if text == other or within(words(text), form) or within(form, words(text))
    )


def common_keywords(program: Program, original: str, second: str) -> frozenset[str]:
    first, other = tests_of(program, original), tests_of(program, second)
    return shared_keywords(first.keywords, other.keywords)


def same_code(program: Program, first: str, second: str) -> bool:
    """Whether two definitions, and all functions they use, have the same text."""
    nodes = program.catalogue.nodes
    if first == second:
        return True
    if ast.dump(nodes[first]) != ast.dump(nodes[second]):
        return False
    used = [sorted(ast.dump(nodes[i]) for i in program.reachable([d])) for d in (first, second)]
    return used[0] == used[1]


def rests_on_content(
    program: Program, definition_id: str, value: str, ignored: frozenset[str] = frozenset()
) -> list[bool]:
    """For each return of a category, whether a positive test of the content leads to it.

    A test with one of the `ignored` keywords does not count as such a test.
    """
    return TestReader(program, definition_id, ignored).returned.get(value, [])


def is_version_of(program: Program, first: str, second: str) -> bool:
    """Whether two definitions are the same function, or one replaced the other."""
    definitions = program.catalogue.definitions
    named = definitions[first].name is not None
    same_name = named and definitions[first].name == definitions[second].name
    return same_name or same_code(program, first, second)


def uses_helper(program: Program, definition_id: str) -> bool:
    """Whether a classifier could itself have asked a helper, or code that is not visible."""
    calls = [c for item in program.functions([definition_id]) for c in program.body(item).calls]
    return any(t.kind not in VISIBLE_CALLS for c in calls for t in c.targets | c.callbacks)


# What a helper was asked


@dataclass(frozen=True)
class Entry:
    """One line of a prompt that holds a source text, or something with the same words."""

    line: int
    text: str  # in the form of `words`
    before: tuple[str, ...]  # words in front of it, such as its number
    after: tuple[str, ...]
    marks: frozenset[str] = frozenset()  # what could number it. Only a single one does
    sources: frozenset[str] = frozenset()  # texts that it shows whole, in the form of `content`
    labelled: frozenset[str] = frozenset()  # the same when a category beside them is left aside


class Disclosure(StrEnum):
    """Whether a prompt told the helper which category a record is stored with."""

    NONE = "NONE"  # No assignment was recognised.
    UNCLEAR = "UNCLEAR"  # The prompt may have assigned it.
    SHOWN = "SHOWN"  # The prompt gave the record its category.


def entries(prompt: str, texts: Iterable[str], categories: Iterable[str]) -> list[Entry]:
    """The prompt lines that carry a source text, or the words of one.

    Only `sources` shows which text a line holds. Shared words leave that open.
    """
    texts = [text for text in texts if text.strip()]
    whole = sorted({content(text) for text in texts}, key=len, reverse=True)
    loose = sorted({words(text) for text in texts} - {words("")}, key=len, reverse=True)
    beside = label_beside(categories)
    found = []
    for number, line in enumerate(prompt.splitlines()):
        shown, spelled = content(line), words(line)
        near = [text for text in whole if text in shown]
        sources = held(line, near)
        labelled = sources | held(beside.sub("|", line), near)
        if sources:
            longest = max(sources, key=lambda text: (len(text), text))
            before, after = next(places(line, longest))
            text = words(longest)
        else:
            text = next((text for text in loose if text in spelled), None)
            if text is None and not labelled:
                continue
            text = text or words("")
            before, _, after = spelled.partition(text)
        first = NUMBERED.match(before)
        marks = frozenset([first[1]] if first else identifiers(before) + identifiers(after))
        sides = tuple(words(before).split()), tuple(words(after).split())
        found.append(Entry(number, text, *sides, marks, sources, labelled))
    return found


def held(line: str, texts: Sequence[str]) -> frozenset[str]:
    """The texts that a line shows whole. One inside a longer one of them is no text of its own."""
    found = [text for text in texts if shows_text(line, text)]
    return frozenset(t for t in found if not any(t != other and t in other for other in found))


def label_beside(categories: Iterable[str]) -> re.Pattern[str]:
    """Finds a category that signs set apart from a text, as in `text (category)`.

    A bare word beside a text may belong to another, longer text.
    """
    names = sorted((re.escape(name) for name in categories if name.strip()), key=len, reverse=True)
    spelled = rf"(?:{'|'.join(names) or '(?!)'})"
    joined = rf"(?:\s*(?:[-=]>|[=:|])|\s+[-–—])\s*{spelled}(?=\s*(?:$|[|\t]))"
    return re.compile(rf"\s*[(\[{{]{spelled}[)\]}}]|{joined}", re.IGNORECASE)


def names_every(prompt: str, listed: Iterable[Entry], categories: Iterable[str]) -> bool:
    """Whether the prompt names every category outside the texts, as criteria must.

    This only recognises a supported form. It shows neither good criteria nor independence.
    """
    lines = dict(enumerate(map(words, prompt.splitlines())))
    lines |= {entry.line: f" {' '.join((*entry.before, *entry.after))} " for entry in listed}
    return all(any(words(name) in line for line in lines.values()) for name in categories)


def names_label(entry: Entry, label: str, others: Iterable[str]) -> bool:
    """Whether a line shows one category next to its text, and not the whole choice."""
    around = [f" {' '.join(part)} " for part in (entry.before, entry.after)]
    shown = any(words(label) in part for part in around)
    return shown and not all(any(words(name) in part for part in around) for name in others)


def disclosure(
    prompt: str,
    listed: Sequence[Entry],
    entry: Entry,
    label: str,
    categories: Collection[str],
    source: Iterable[tuple[str, str]],
) -> Disclosure:
    """Whether the prompt assigns this category to the record of one line.

    A category in the criteria, or one that the original record names itself, assigns nothing.
    `source` holds the lines of the original records, each with its words.
    """
    if names_label(entry, label, categories):
        near = [(line, spelled) for line, spelled in source if entry.text in spelled]
        own = [w for line, w in near if any(shows_text(line, text) for text in entry.labelled)]
        if not any(label_to_text(entry, label) in line for line in own):
            named = any(words(label) in w.replace(entry.text, "  ", 1) for _, w in near)
            return Disclosure.UNCLEAR if named else Disclosure.SHOWN
    unclear = may_assign(prompt, listed, entry, label, categories)
    return Disclosure.UNCLEAR if unclear else Disclosure.NONE


def label_to_text(entry: Entry, label: str) -> str:
    """The part of a line from the category to the text, to look for in the source."""
    before, after = f" {' '.join(entry.before)} ", f" {' '.join(entry.after)} "
    first, last = before.find(words(label)), after.rfind(words(label))
    start = before[first:] if first >= 0 else ""
    end = after[: last + len(words(label))] if last >= 0 else ""
    return words(start + entry.text + end)


def may_assign(
    prompt: str, listed: Sequence[Entry], entry: Entry, label: str, categories: Collection[str]
) -> bool:
    """Whether another line may give the record this category, such as `3: fern` or `Now: fern`.

    Lines that give each category once are the list of choices, also when they are numbered.
    A number of the record beside the category, in any line, may assign it too.
    """
    taken = {other.line for other in listed}
    given = {}
    lines = [(n, line) for n, line in enumerate(prompt.splitlines()) if line.strip()]
    for number, line in lines:
        found = None if number in taken else whole_value(line, categories)
        if found is not None:
            given[number] = found
    before, after = [], []
    for number, line in lines:
        if number not in taken:
            found = numbers_beside(line, categories)
            before += found[0]
            after += found[1]
    if sorted(name for _, name in before) == sorted(categories):
        before = []
    own = {word for word in entry.before if word.isdecimal()}
    if any(name == label and number in own for number, name in before + after):
        return True
    if sorted(name for _, name in given.values()) == sorted(categories):
        return False
    following = next((number for number, _ in lines if number > entry.line), None)
    return any(
        name == label and (number == following or (key and set(key) <= set(entry.before)))
        for number, (key, name) in given.items()
    )


def numbers_beside(line: str, categories: Iterable[str]) -> tuple[list, list]:
    """Numbers directly before a category (`"0": "fern"`), and others directly after one."""
    line, before, after, taken = words(line), [], [], set()
    names = [(name, re.escape(words(name))) for name in categories]
    for name, spelled in names:
        for found in re.finditer(rf"(?=((?: \d+)+){spelled})(?<!\d)", line):
            before += [(number, name) for number in found[1].split()]
            taken.add(found.start(1) + 1)
    for name, spelled in names:
        for found in re.finditer(rf"{spelled}(?=((?:\d+ )+))", line):
            if found.start(1) not in taken:
                after += [(number, name) for number in found[1].split()]
    return before, after


def whole_value(line: str, categories: Iterable[str]) -> tuple[tuple[str, ...], str] | None:
    """The words before a category that ends a line after a sign, when it names no other one."""
    named = [name for name in categories if words(name) in words(line)]
    if len(named) != 1:
        return None
    spelled = r"[\W_]+".join(map(re.escape, words(named[0]).split()))
    found = re.search(rf"(?:^|[^\w\s])[\W_]*{spelled}[\W_]*$", line.casefold())
    return (tuple(words(line[: found.start()]).split()), named[0]) if found else None


# Which record a reply answers

IDENTIFIER = re.compile(r"\d+(?:\.\d+)+|[^\W_]*\d[^\W_]*")
LETTER = re.compile(r"[\W_]*([^\W\d_])[.):\]]")  # as in `b) text`
# A number that opens a prompt line is the number of its record, whatever other ones follow.
NUMBERED = re.compile(r"[\W_]*(?:[^\W\d_]+\s*)?(\d+)\s*(?:[.:](?!\d)|[)\]|\t]|[-–—]\s)")


def identifiers(text: str) -> list[str]:
    """What could number a record: anything with a digit, or a single letter that opens a line.

    A number that has another meaning cannot be told apart, so it can only leave doubt.
    """
    letter = LETTER.match(text)
    return ([letter[1].casefold()] if letter else []) + IDENTIFIER.findall(text.casefold())


def whole_word(text: str) -> str:
    return rf"(?<![^\W_]){re.escape(text)}(?![^\W_])"


class ReplyReader:
    """Finds the identifiers in a reply, apart from digits in the names of the categories."""

    def __init__(self, listed: Sequence[Entry], categories: Collection[str]):
        self.categories = categories
        # A decimal such as `0.95` numbers nothing unless the prompt numbers its records so.
        self.decimals = any("." in mark for entry in listed for mark in entry.marks)

    def marks(self, text: str) -> list[str]:
        for name in self.categories:
            if not name.isdecimal() and any(sign.isdigit() for sign in name):
                text = re.sub(whole_word(name), " ", text, flags=re.IGNORECASE)
        return [mark for mark in identifiers(text) if self.decimals or "." not in mark]

    def answers(self, text: str) -> int:
        """How often a text names a category."""
        return sum(
            len(re.findall(whole_word(name), text, re.IGNORECASE))
            for name in self.categories
            if name.strip()
        )

    def around(self, text: str, value: str) -> tuple[list[str], list[str]]:
        """The identifiers before and after the category that was read from this text."""
        found = re.search(whole_word(value), text, re.IGNORECASE) if value.strip() else None
        if found is None:
            return self.marks(text), []
        return self.marks(text[: found.start()]), self.marks(text[found.end() :])


def names_record(
    before: Collection[str], after: Collection[str], entry: Entry, marks: Collection[str]
) -> bool:
    """Whether every identifier of a reply item is one of the record.

    Its place before or after the category does not matter. An identifier that contradicts the
    others leaves the item without a record.
    """
    own = {*marks} if len(marks) == 1 else set()
    return {*before, *after} <= own | without_digits(entry.before)


def entry_of(
    part: ReplyPart, value: str, listed: Sequence[Entry], categories: Collection[str]
) -> Entry | None:
    """The prompt line that one piece of a reply answers, or None when that is not shown.

    Identifiers are compared as they stand. No number is converted and no key has a meaning.
    Where a line has several numbers and none opens it, none of them is known to be its own.
    """
    if not listed or (len(listed) > 1 and part.size is None):
        return None
    reader, piece, response = ReplyReader(listed, categories), piece_text(part), part.reply.response
    before, after = reader.around(piece, value)
    if len(listed) == 1:
        (entry,) = listed
        if not before and not after:  # the rest of the reply may still name a record
            before, after = reader.around(response or "", value)
        if not before and not after and part.key is None and part.size is not None:
            if reader.answers(response or "") > 1:
                return None  # another answer may belong to a line that is no known record
        given = entry.marks or set(reader.marks(part.reply.prompt.replace("\n", " | ")))
        return entry if not given or names_record(before, after, entry, given) else None
    names = without_digits(words(re.sub(whole_word(value), " ", piece, count=1)).split())
    marks = {*names, *before, *after}
    owners = [[e for e in listed if mark in e.marks or mark in e.before] for mark in marks]
    single = {id(found[0]): found[0] for found in owners if len(found) == 1}
    if len(single) == 1:
        (entry,) = single.values()
        return entry if names_record(before, after, entry, entry.marks) else None
    if single or before or after or part.key is not None:
        return None  # its number belongs to several lines, or to none
    if part.order is None or part.size != len(listed):
        return None
    # Numbers that the code cut away must not contradict the order.
    every = reader.marks(response or "")
    answers = len(every) == len(listed) and set(every) <= set(categories)
    agree = len(every) == len(listed) and all(
        {mark} == entry.marks for mark, entry in zip(every, listed, strict=True)
    )
    return listed[part.order] if not every or answers or agree else None


def without_digits(found: Iterable[str]) -> set[str]:
    """Words that a prompt line and a reply can share to name a record without a number."""
    return {word for word in found if not any(sign.isdigit() for sign in word)}


def piece_text(part: ReplyPart) -> str:
    """One piece of a reply as text, with the key that it had. The order of fields is left out."""
    items: list[Any] = [] if part.key is None else [f"{part.key}:"]
    match part.content:
        case str():
            items.append(part.content)
        case dict():
            items += sorted(f"{key}: {value}," for key, value in part.content.items())
        case list() | tuple():
            items += [f"{value}," for value in part.content]
    return " ".join(items)


def is_constant(node: ast.expr) -> bool:
    """A literal, or a display of literals."""
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(is_constant(part) for part in node.elts)
    return isinstance(node, ast.Constant) or is_empty(node)
