"""Categories that the recorded task names, and the role it gives each (Step 5).
P0 §4 condition 6. Only the run's given input is read, never anything the root wrote.
A category is substantive only on positive evidence; finding no residual wording is
not enough. The word patterns are general and hold no category of any task.
"""

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .ledger import Ledger, Scope

IGNORE = re.IGNORECASE
# Words that introduce a list of categories.
NOUN = r"(?:categor(?:y|ies)|class(?:es)?|labels?|types?|kinds?|tags?)"
INTRODUCES = re.compile(
    r"\b(categor(y|ies|i[sz]\w+)|class(es)?|classif\w+|labell?(s|ed|ing)?|types?|kinds?|tags?)\b",
    IGNORE,
)
# How a task declares that a list holds its categories, and all of them.
NUMBERS = {
    word: number
    for number, word in enumerate(
        (
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
        ),
        start=2,
    )
}
COUNTED = re.compile(rf"\b({'|'.join(NUMBERS)}|\d+)\s+(?:[\w-]+\s+){{0,3}}{NOUN}\b", IGNORE)
DECLARES = re.compile(
    rf"\bone of\b(?:\s+[\w-]+){{0,5}}\s+{NOUN}\b|\bone of\W*$|\b{NOUN}\s+(?:are|is)\W*$"
    r"|\b(?:assign|categori[sz]e|classify|label|sort|tag)\b.*\b(?:as|into|to|under|with)\b"
    rf"|^\W*(?:(?:the|allowed|available|following|permitted|possible|valid)\s+){{0,3}}{NOUN}"
    r"\s*(?:\([^)]*\))?\W*$",
    IGNORE,
)
OPEN_START = re.compile(
    r"\b(?:such as|for (?:example|instance)|e\.g|examples?|includ(?:e|es|ed|ing)|at least"
    rf"|some(?:\s+[\w-]+){{0,3}}\s+{NOUN})\b|\blike\W*$",
    IGNORE,
)
OPEN_END = re.compile(r"\b(?:etc|and (?:so on|more|others)|among others)\b|\.\.\.|…", IGNORE)
ADDS = re.compile(
    rf"\b(?:additional|extra|further|more|new|other|own)\s+(?:[\w-]+\s+)?{NOUN}\b"
    r"|\bnot (?:an? |the )?(?:complete|exhaustive|full)\b",
    IGNORE,
)
CLOSES = re.compile(r"\bno (?:additional|further|more|other)\b", IGNORE)
# A statement that starts with one of these, after filler words, documents a role that P0 §4
# excludes: a residual category, an uncertainty marker or a placeholder.
THINGS = (
    r"(cases?|categor(y|ies)|class(es)?|items?|kinds?|labels?|questions?|records?|texts?|types?)"
)
FILLER = (
    r"^(\W|\b(a|an|the|for|if|when|only|just|it|its|this|that|which|is|are|be|to|of|as|you|we|used?"
    rf"|should|must|{THINGS})\b)*"
)
RESIDUAL = (
    r"none of (the|these|those|them)\b|(any|every)(thing|one|body) else\b|nothing else\b"
    rf"|(any|all|every) (the )?(others?|remaining|rest)( {THINGS})?\W*$"
    r"|(does|do|did|can|could|will)( not|n['’]t|not) (clearly )?(fit|match|belong|fall)\b"
    rf"[\w ]*\b(any|above|other|elsewhere|{THINGS})\b"
    r"|not covered (above|elsewhere|by (any|the)\b)"
    rf"|(catch-?all|fall-?back|default|residual)( {THINGS})?\W*$"
)
UNCERTAIN = (
    r"not (sure|certain|clear)|un(sure|certain|clear)|in doubt|insufficient (evidence|information)"
    r"|can( ?not|['’]t) (be )?(classif|decide|determine|tell)\w*"
)
PLACEHOLDER = r"placeholder|(for )?display only|only (for display|displayed|shown)"
DOCUMENTS = re.compile(rf"{FILLER}\b({RESIDUAL}|{UNCERTAIN}|{PLACEHOLDER})", IGNORE)
# Any of these near the category only raises doubt.
REMAINDER = (
    r"(any|every)(thing|one|body)? (else|other)|(all|any) (of )?(the )?(others?|rest|remaining)"
    r"|none of|nothing else|no other|(not|\w+n['’]t) (\w+ )?(fit|match|belong|fall|covered)|otherwise"
    r"|catch-?all|fall-?back|default|left-?overs?|residual|miscellaneous|remaining|remainder"
)
VAGUE = (
    rf"{UNCERTAIN}|{PLACEHOLDER}|un(known|determined|decided|specified)|ambiguous|insufficient"
    r"|missing|blank|empty|dummy|not (known|applicable)|n/a|display(ed)?"
)
REMAINS = re.compile(rf"\b({REMAINDER})\b", IGNORE)
DOUBTS = re.compile(rf"\b({REMAINDER}|{VAGUE})\b", IGNORE)
# A statement that starts with one of these states that a category is an ordinary one.
STATES_ROLE = re.compile(
    rf"^\W*(?:an?\s+(?:genuine|normal|ordinary|proper|real|regular|substantive)\b(?:\s+{NOUN})?"
    rf"|an?\s+{NOUN}\s+(?:in its own right|like (?:all|any|the) others?)"
    r"|not\s+(?:an?|the)\s+(?:catch-?all|default|fall-?back|placeholder|remainder|residual)"
    rf"(?:\s+{NOUN})?\W*$)",
    IGNORE,
)
NEGATES = re.compile(r"\b(not|never|nor|neither|cannot|without)\b|n['’]t\b", IGNORE)
# A category with one of these words in its own name may be no ordinary one.
SUSPECT_WORDS = {
    *("blank", "default", "else", "empty", "misc", "miscellaneous", "missing", "na", "nil"),
    *("none", "null", "other", "others", "pending", "placeholder", "remainder", "rest", "tbd"),
    *("uncategorised", "uncategorized", "uncertain", "unclassified", "unclear", "undefined"),
    *("undetermined", "unknown", "unlabelled", "unlabeled", "unspecified", "unsure"),
}
# How a task tells its reader to give a category.
GIVE = (
    r"(?:answer|assign|choose|classify|give|label|mark|output|pick|put|return|select|set|use|write)"
)
WHEN = r"(?:for|if|when|whenever|where|unless)"

QUOTES = {"'": "'", '"': '"', "`": "`", "‘": "’", "“": "”", "**": "**"}
QUOTED = "|".join(rf"{re.escape(a)}[^\n]+?{re.escape(b)}(?!\w)" for a, b in QUOTES.items())
NAME = re.compile(rf"^(?:(?:and|or)\s+)?(?P<name>{QUOTED}|[^\s(:=][^(:=,;|]*)(?P<note>.*)$", re.S)
NOTE_STARTS = re.compile(rf"\s+(?:[-–—]\s|{WHEN}\s)", IGNORE)
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(?P<item>\S.*)$")
SENTENCE_END = re.compile(r"(?<=[.!?])(?=\s|$)|\n")
QUOTED_RUN = re.compile(rf"(?:{QUOTED})(?:\s*(?:,|/|\||\band\b|\bor\b)+\s*(?:{QUOTED}))+")
MAX_WORDS = 6  # in the name of a category


class Role(StrEnum):
    ORDINARY = "ORDINARY"  # Named on equal terms with the other categories.
    EXCLUDED = "EXCLUDED"  # Not a task category, or documented as residual.
    UNCLEAR = "UNCLEAR"  # The evidence does not settle the role.


class RoleReason(StrEnum):
    # Positive evidence of a substantive role
    LISTED_AS_A_PEER = "LISTED_AS_A_PEER"  # In the closed list, on equal terms.
    DEFINED_LIKE_THE_OTHERS = "DEFINED_LIKE_THE_OTHERS"  # Every listed category is described.
    STATED_AS_ORDINARY = "STATED_AS_ORDINARY"  # The task calls it ordinary.
    # Membership and completeness
    INPUT_NOT_RECORDED = "INPUT_NOT_RECORDED"  # Part of the run's input is missing.
    NO_CATEGORY_LIST = "NO_CATEGORY_LIST"  # No task list that the function follows.
    LIST_NOT_COMPLETE = "LIST_NOT_COMPLETE"  # Nothing declares it as the whole set.
    LISTS_DISAGREE = "LISTS_DISAGREE"  # The task's lists differ.
    NOT_NAMED_BY_THE_TASK = "NOT_NAMED_BY_THE_TASK"  # A closed list leaves the default out.
    MAPPING_NOT_SETTLED = "MAPPING_NOT_SETTLED"  # Default may stand for a listed category.
    # The documented role
    DOCUMENTED_EXCLUSION = "DOCUMENTED_EXCLUSION"  # Residual, uncertain or a placeholder.
    CONTRADICTORY_ROLE = "CONTRADICTORY_ROLE"  # Statements about it conflict.
    SUSPECT_NAME = "SUSPECT_NAME"  # Its name looks residual.
    SUSPECT_WORDING = "SUSPECT_WORDING"  # Doubtful wording near the category.
    DESCRIBED_BY_OTHER_CATEGORIES = "DESCRIBED_BY_OTHER_CATEGORIES"  # Defined via other categories.
    DESCRIBED_UNLIKE_THE_OTHERS = "DESCRIBED_UNLIKE_THE_OTHERS"  # Unlike its peers.


@dataclass(frozen=True)
class Listed:
    """One entry of a category list in the task."""

    name: str
    note: str  # what the list says about it, empty when it only names it


@dataclass(frozen=True)
class CategoryList:
    """A list of categories in the task."""

    items: tuple[Listed, ...]
    closed: bool  # the task declares it as its set of categories, and nothing leaves it open

    @property
    def names(self) -> frozenset[str]:
        return frozenset(item.name for item in self.items)


@dataclass(frozen=True)
class Specification:
    """The task text and the category lists found in it."""

    texts: tuple[str, ...]
    lists: tuple[CategoryList, ...]
    complete: bool  # False when part of what the run was given is not recorded as text
    evidence_ids: tuple[str, ...]

    def role(
        self, default: str, others: Iterable[str], mapped: bool = False
    ) -> tuple[Role, RoleReason]:
        """The role of a function's default among the categories of the task.

        `mapped` tells that the root's code may translate the default into another category.
        """
        others = set(others)
        followed = [found for found in self.lists if len(others & found.names) >= 2]
        declared = [found for found in followed if found.closed]
        if not self.complete:
            return Role.UNCLEAR, RoleReason.INPUT_NOT_RECORDED
        if not followed:
            return Role.UNCLEAR, RoleReason.NO_CATEGORY_LIST
        if not declared:
            return Role.UNCLEAR, RoleReason.LIST_NOT_COMPLETE
        listed = declared[0].names
        if any(found.names != listed for found in declared) or any(
            found.names - listed for found in followed
        ):
            return Role.UNCLEAR, RoleReason.LISTS_DISAGREE
        following = [clause for text in self.texts for clause in unnamed(text, {default, *listed})]
        if any(ADDS.search(clause) for clause in following):
            return Role.UNCLEAR, RoleReason.LIST_NOT_COMPLETE
        if default not in listed:
            return self.unlisted(default, listed, mapped or listed != others, following)
        return self.documented(default, declared, following)

    def unlisted(
        self, default: str, listed: frozenset[str], mapped: bool, following: list[str]
    ) -> tuple[Role, RoleReason]:
        """A default outside the closed list is excluded once nothing can link it to the task."""
        named = any(plain(default) in plain(text) for text in self.texts) and plain(default).strip()
        if mapped or named or any(resembles(default, name) for name in listed):
            return Role.UNCLEAR, RoleReason.MAPPING_NOT_SETTLED
        if any(REMAINS.search(clause) for clause in following):
            return Role.UNCLEAR, RoleReason.LIST_NOT_COMPLETE  # it speaks of further cases
        return Role.EXCLUDED, RoleReason.NOT_NAMED_BY_THE_TASK

    def statements(self, name: str) -> list[tuple[str, str]]:
        """What the task says about one category outside its lists, each with its clause."""
        found = []
        for clause in (clause for text in self.texts for clause in clauses(text)):
            said = attached_statement(clause, name) if mentions(clause, name) else None
            if said:
                found.append((said, without(clause, name)))
        return found

    def documented(
        self, default: str, declared: list[CategoryList], following: list[str]
    ) -> tuple[Role, RoleReason]:
        """The role of a listed default. Clear statements come before wording that is only near."""
        others = declared[0].names - {default}
        notes = [(i.note, i.note) for found in declared for i in found.items if i.name == default]
        attached = [*notes, *self.statements(default)]
        documents = [clause for said, clause in attached if DOCUMENTS.search(said)]
        stated = any(states_role(said) for said, _ in attached)
        denied = any(NEGATES.search(DOUBTS.sub(" ", clause)) for clause in documents)
        if denied or (documents and stated):
            return Role.UNCLEAR, RoleReason.CONTRADICTORY_ROLE
        if documents:
            return Role.EXCLUDED, RoleReason.DOCUMENTED_EXCLUSION
        if stated:
            return Role.ORDINARY, RoleReason.STATED_AS_ORDINARY
        if any(mentions(said, other) for said, _ in attached for other in others):
            return Role.UNCLEAR, RoleReason.DESCRIBED_BY_OTHER_CATEGORIES
        near = [clause for clause in following if REMAINS.search(clause)]
        near += self.near(default, others)
        doubtful = any(NEGATES.search(said) or DOUBTS.search(said) for said, _ in attached)
        if doubtful or any(DOUBTS.search(clause) for clause in near):
            return Role.UNCLEAR, RoleReason.SUSPECT_WORDING
        noted = {bool(item.note) for found in declared for item in found.items}
        alone = self.beyond(default, declared) and not all(
            self.beyond(other, declared) for other in others
        )
        if len(noted) > 1 or alone:
            return Role.UNCLEAR, RoleReason.DESCRIBED_UNLIKE_THE_OTHERS
        if noted == {True}:
            return Role.ORDINARY, RoleReason.DEFINED_LIKE_THE_OTHERS
        if is_suspect(default):
            return Role.UNCLEAR, RoleReason.SUSPECT_NAME
        return Role.ORDINARY, RoleReason.LISTED_AS_A_PEER

    def beyond(self, name: str, declared: list[CategoryList]) -> list[str]:
        """Statements about a category that its entry in a list does not already hold."""
        notes = [plain(i.note) for found in declared for i in found.items if i.name == name]
        said = [said for said, _ in self.statements(name)]
        return [text for text in said if not any(plain(text) in note for note in notes)]

    def near(self, default: str, others: Iterable[str]) -> list[str]:
        """Clauses that use the category's name without saying what it is for."""
        found = []
        for clause in (clause for text in self.texts for clause in clauses(text)):
            if mentions(clause, default) and attached_statement(clause, default) is None:
                rest = without(clause, default)
                if REMAINS.search(rest) or refers_to_category(clause, default, others):
                    found.append(rest)
        return found


def states_role(said: str) -> bool:
    """Whether a statement calls the category an ordinary one, with nothing against it."""
    found = STATES_ROLE.search(said)
    rest = said[found.end() :] if found else ""
    return found is not None and not (NEGATES.search(rest) or DOUBTS.search(rest))


def resembles(name: str, listed: str) -> bool:
    """Whether one name could be a short or longer form of the other."""
    first, second = (plain(text).replace(" ", "") for text in (name, listed))
    short, long = sorted((first, second), key=len)
    return len(short) >= 3 and long.startswith(short)


def plain(text: str) -> str:
    """Words only, so that a name is found in any spelling of case and punctuation."""
    words = re.findall(r"[^\W_]+", text.casefold())
    return f" {' '.join(words)} "


def is_suspect(name: str) -> bool:
    """Whether a name looks like a residual or placeholder category."""
    words = plain(name).split()
    return not words or bool(SUSPECT_WORDS & {*words, "".join(words)})


# Statements about a category


def whole_name(name: str) -> str:
    return rf"(?<!\w){re.escape(name)}(?!\w)"


def mentions(text: str, name: str) -> bool:
    return re.search(whole_name(name), text, IGNORE) is not None


def without(text: str, name: str) -> str:
    return re.sub(whole_name(name), " ", text, flags=IGNORE)


def clauses(text: str) -> Iterator[str]:
    for sentence in SENTENCE_END.split(text):
        yield from sentence.split(";")


def unnamed(text: str, every_name: set[str]) -> Iterator[str]:
    """Clauses right after a list that name no category, such as `The last one is a rest`."""
    after_list = False
    for clause in clauses(text):
        if re.search(r"[^\W\d_]", clause) is None:
            continue
        named = [name for name in every_name if mentions(clause, name)]
        if after_list and not named and CLOSES.search(clause) is None:
            yield clause
        starts = any(re.match(rf"\W*{whole_name(name)}", clause, IGNORE) for name in named)
        after_list = len(named) > 1 or starts


def attached_statement(clause: str, name: str) -> str | None:
    """What a definition of a category, or an instruction to give it, says about it."""
    close, wide = r"['\"`’”*]*", rf"['\"`‘“*]*{whole_name(name)}"
    forms = (
        rf"^\W*(?:{GIVE}\s+)?(?:the\s+)?(?:{NOUN}\s+)?{wide}{close}\s*(?:{NOUN}\s+)?"
        r"(?:[(=:–—]|-\s|(?:means|covers|includes|is)\b)(.*)$",
        rf"\b{GIVE}\b[^,:]*?{wide}{close}\s*,?\s*(?:only\s+|just\s+)?{WHEN}\b(.*)$",
        rf"^\W*{WHEN}\b(.*?),?\s*(?:then\s+|please\s+|just\s+)*{GIVE}\b[^,:]*?{wide}{close}\W*$",
    )
    for form in forms:
        found = re.search(form, clause, IGNORE)
        if found:
            return without(found[found.lastindex], name).strip()
    # `Everything else is X`, which only counts when it documents an excluded role.
    found = re.search(rf"^(.*?)\b(?:is|are|be|as|under)\b.*?{wide}{close}\W*$", clause, IGNORE)
    return found[1].strip() if found and DOCUMENTS.search(found[1]) else None


def refers_to_category(clause: str, name: str, others: Iterable[str]) -> bool:
    """Whether a clause uses the name as a category and not just as a word."""
    in_quotes = any(f"{a}{name}{b}" in clause for a, b in QUOTES.items())
    return (
        in_quotes
        or INTRODUCES.search(clause) is not None
        or any(mentions(clause, other) for other in others)
    )


# Lists of categories


def read_item(text: str) -> Listed | None:
    """A list entry's name and any note, or None."""
    found = NAME.match(text.strip())
    if found is None:
        return None
    name, note = found["name"].strip(), found["note"]
    mark = next((a for a, b in QUOTES.items() if name.startswith(a) and name.endswith(b)), None)
    if mark is not None and len(name) > 2 * len(mark):
        name = name[len(mark) : -len(mark)]
    else:
        start = NOTE_STARTS.search(name)
        if start:
            name, note = name[: start.start()], name[start.start() :] + note
        name = name.rstrip(" .!?")
    if not name or len(name.split()) > MAX_WORDS:
        return None
    return Listed(name.strip(), note.strip(" \t.:-–—="))


def split_items(text: str) -> list[str]:
    """Cut a list at its separators, but not inside brackets or quotes."""
    mark = next((mark for mark in (";", "|") if mark in text), ",")
    guarded = re.compile(rf"{QUOTED}|\([^)]*\)|{re.escape(mark)}|[^{re.escape(mark)}]", re.S)
    items = [""]
    for piece in (m[0] for m in guarded.finditer(text)):
        if piece == mark:
            items.append("")
        else:
            items[-1] += piece
    last = re.split(r"\s+or\s+", items[-1].strip()) if mark == "," else [items[-1]]
    plain_end = len(last) == 2 and all(last) and not re.search(r"[(:=]", items[-1])
    return [item for item in (*items[:-1], *(last if plain_end else items[-1:])) if item.strip()]


def as_list(items: Iterable[str], before: str, after: str = "") -> CategoryList | None:
    """The categories of a list, with what introduces it and the text that holds it."""
    found = [read_item(item) for item in items]
    if len(found) < 2 or None in found:
        return None
    counted = [match[1].casefold() for match in COUNTED.finditer(before)]
    fits = not counted or int(NUMBERS.get(counted[-1], counted[-1])) == len(found)
    is_open = OPEN_START.search(before) or OPEN_END.search(after)
    declares = DECLARES.search(before) is not None
    return CategoryList(tuple(found), declares and fits and not is_open)


def inline_lists(text: str) -> Iterator[CategoryList]:
    """Lists such as `one of three types: a, b or c`, or a run of quoted names."""
    for sentence in SENTENCE_END.split(text):
        introduced = INTRODUCES.search(sentence)
        if introduced is None:
            continue
        for colon in re.finditer(":", sentence[introduced.end() :]):
            at = introduced.end() + colon.start()
            rest = sentence[at + 1 :]
            found = as_list(split_items(rest.strip()), sentence[:at], rest)
            if found:
                yield found
                break  # later colons belong to the descriptions
        else:
            for run in QUOTED_RUN.finditer(sentence, introduced.end()):
                items = [match[0] for match in re.finditer(QUOTED, run[0])]
                found = as_list(items, sentence[: run.start()], sentence[run.end() :])
                if found:
                    yield found


def bullet_lists(text: str) -> Iterator[CategoryList]:
    """Lists with one category per line under a line that introduces them."""
    lines = text.splitlines()
    for number, line in enumerate(lines):
        if INTRODUCES.search(line) is None or BULLET.match(line):
            continue
        items: list[str] = []
        for following in lines[number + 1 :]:
            found = BULLET.match(following)
            if found:
                items.append(found["item"])
            elif items and following.strip() and following[0].isspace():
                items[-1] += f" {following.strip()}"  # a longer description
            elif items or following.strip():
                break
        listed = as_list(items, line, " ".join(items))
        if listed:
            yield listed


def given_texts(value: Any) -> Iterator[str | None]:
    """Every text in the run's input, and None for a part that was not recorded."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        if set(value) == {"unobserved"}:
            yield None
        for part in value.values():
            yield from given_texts(part)
    elif isinstance(value, (tuple, list)):
        for part in value:
            yield from given_texts(part)


def read_specification(ledger: Ledger) -> Specification:
    """The task as the root run received it, from its own `node_start`."""
    (start,) = [e for e in ledger.events if e.kind == "node_start" and e.scope is Scope.ROOT]
    found = list(given_texts(start.raw["inputs"]))
    texts = tuple(dict.fromkeys(text for text in found if text is not None))
    lists = (item for text in texts for read in (inline_lists, bullet_lists) for item in read(text))
    return Specification(texts, tuple(dict.fromkeys(lists)), None not in found, (start.id,))
