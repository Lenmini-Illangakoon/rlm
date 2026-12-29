"""The one message that would go back to the root (Step 8, P0 §7, v3.3 §7.1).
Every name, count and record comes from the run's own evidence. The message asks for a
small check, shows no stored label, and claims no error. Nothing here is sent.
"""

import json
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .candidates import ResultRow
from .dependence import RelevanceRow, Slice, Spread
from .evaluator import Function
from .exposure import UNIT, Measure
from .feasibility import (
    AuditMethod,
    EndState,
    FeasibilityRow,
    RowFeasibility,
    lines_of,
    shown_texts,
)
from .independence import Original, content, words
from .marks import bare
from .models import Share
from .risks import RiskRow

EXCERPT_WORDS = 5  # enough to recognise a record beside its position
SHORT_LABEL = 4  # shorter labels occur inside unrelated names by chance


class FeedbackGap(StrEnum):
    """Why a required part of the message cannot be written. The message is then not proposed."""

    LABELS_NOT_NAMED = "LABELS_NOT_NAMED"  # No usable variable holds the sampled labels.
    TEXTS_NOT_NAMED = "TEXTS_NOT_NAMED"  # No usable variable holds every sampled text.
    RECORD_NOT_DESCRIBED = "RECORD_NOT_DESCRIBED"  # No words of a text can be shown.
    MEMBERS_NOT_NAMED = "MEMBERS_NOT_NAMED"  # The list behind the exposure is not settled.


@dataclass(frozen=True)
class RequestedRecord:
    """One record to check: its zero-based position and a few words of its own text."""

    position: int
    excerpt: str


@dataclass(frozen=True)
class Concern:
    """What the message says about one risk. A name that would reveal a label is left out."""

    function: str | None  # the classifier, as the root named it
    replaced: bool  # whether that name now stands for another definition
    labels: str  # the variable that still holds the labels
    label_place: str  # where a record keeps its label, written as code
    fallback: Share
    exposure: Share
    members: str | None  # the list whose members the labels decided on
    texts: str  # the variable that holds the original texts
    same_positions: bool  # whether the texts stand at the positions of the labels
    records: tuple[RequestedRecord, ...]  # in the order of the planned sample


def parted(name: str) -> str:
    """A name with a space where a new part begins, as in `myList`, `XMLList` or `list2`."""
    found = name[:1]
    for place in range(1, len(name)):
        before, sign, after = name[place - 1], name[place], name[place + 1 : place + 2]
        capital = sign.isupper() and (before.islower() or (before.isupper() and after.islower()))
        number = before.isalnum() and sign.isalnum() and before.isdigit() != sign.isdigit()
        found += f" {sign}" if capital or number else sign
    return found


def reveals(name: str, label: str) -> bool:
    """Whether a part of a name is a label, or begins with it as a plural does."""
    names = {words(name), words(parted(name))}
    cores = {words(label).strip(), words(parted(label)).strip()} - {""}
    endings = {core: "" if len(core) >= SHORT_LABEL else " " for core in cores}
    return any(f" {core}{endings[core]}" in form for core in cores for form in names)


def excerpts(text: str, hidden: Iterable[str], size: int) -> Iterator[str]:
    """Runs of words from the text, first ones first, without any hidden label."""
    unwanted = [words(label) for label in hidden]
    parts = text.split()
    for start in range(max(1, len(parts) - size + 1)):
        found = " ".join(parts[start : start + size])
        if words(found).strip() and not any(label in words(found) for label in unwanted):
            yield found


class Describer:
    """Names what the root can find in its own REPL for one qualifying row."""

    def __init__(
        self,
        state: EndState,
        index: int,
        row: ResultRow,
        relevance: RelevanceRow,
        risk: RiskRow,
        feasibility: FeasibilityRow,
        answer: Slice,
        method: AuditMethod,
    ):
        assert feasibility.sample is not None  # Question D planned one for every row it assessed
        self.state, self.row, self.relevance, self.risk = state, row, relevance, risk
        self.answer, self.sample = answer, feasibility.sample
        self.facts = RowFeasibility(state, index, row, risk, self.sample, answer, method)
        self.hidden: frozenset[str] = frozenset()
        self.stored = {p: bare(self.facts.verifier.labels[p]) for p in self.sample.positions}

    def is_safe(self, name: str) -> bool:
        return not any(reveals(name, label) for label in self.hidden)

    def describe(self, hidden: frozenset[str]) -> Concern | FeedbackGap:
        """Everything the message needs, or the first part that the evidence cannot give.

        `hidden` holds the stored labels of every risk that could share the message.
        """
        self.hidden = hidden
        labels = self.label_holder()
        if labels is None:
            return FeedbackGap.LABELS_NOT_NAMED
        found = self.text_holder(labels)
        if found is None:
            return FeedbackGap.TEXTS_NOT_NAMED
        texts, same_positions = found
        members = self.member_list()
        if members is None:
            return FeedbackGap.MEMBERS_NOT_NAMED
        records = [self.record(p, None if same_positions else texts) for p in self.stored]
        if None in records:
            return FeedbackGap.RECORD_NOT_DESCRIBED
        function = self.state.program.catalogue.definitions[self.row.candidate_id].name
        exposure = self.relevance.exposure
        return Concern(
            function=function if self.is_safe(function) else None,
            replaced=self.is_replaced(function),
            labels=labels,
            label_place=self.label_place(labels),
            fallback=self.risk.fallback,
            exposure=Share(exposure.exposed, exposure.members, exposure.unit),
            members=members if self.is_safe(members) else None,
            texts=texts,
            same_positions=same_positions,
            records=tuple(records),
        )

    # Names

    def label_place(self, name: str) -> str:
        return f"{name}[i]" + "".join(f"[{key!r}]" for key in self.row.path)

    def is_replaced(self, function: str) -> bool:
        """Whether the root has defined something else under the name of the classifier."""
        now = bare(self.state.values.get(function))
        return isinstance(now, Function) and now.definition_id != self.row.candidate_id

    def label_holder(self) -> str | None:
        """A variable that holds the label of every sampled record, the original one first."""
        names = [name for name in self.state.values if name in self.state.snapshot]
        names.sort(key=lambda name: name != self.row.version.binding)
        for name in names:
            value = self.state.values[name]
            holds = all(self.facts.holds_label(value, position) for position in self.stored)
            if holds and self.is_safe(self.label_place(name)):
                return name
        return None

    def text_holder(self, labels: str) -> tuple[str, bool] | None:
        """A variable with every sampled text. One without the labels is preferred."""
        wanted = {p: [self.facts.original(text) for text in self.texts(p)] for p in self.stored}
        names = [name for name in self.state.snapshot if name != "answer" and self.is_safe(name)]
        names.sort(key=lambda name: name == labels)
        # The very same texts come first. Then case and spacing may differ, and nothing else.
        for exact in (True, False):
            for name in names:
                value = self.state.snapshot[name]
                if all(shows(item_at(value, p), texts, exact) for p, texts in wanted.items()):
                    return name, True
        every = [text for texts in wanted.values() for text in texts]
        for name in names:
            lines = self.searched_lines(name)
            if every and all(any(map(text.shown_in, lines)) for text in every):
                return name, False
        return None

    def member_list(self) -> str | None:
        """The list that Question A counted, by the name it had when it was paired."""
        spread = Spread(self.answer, self.row, settled_only=True)
        statements, _ = spread.path()
        measure = Measure(spread)
        found = {read.name for s in statements if (read := measure.paired(s)) is not None}
        return found.pop() if len(found) == 1 else None

    # Records

    def texts(self, position: int) -> list[str]:
        """What the classifier read for a record, in the order of its arguments."""
        made = self.facts.verifier.made[position]
        found = made.arguments if made else ()
        return [text for text in found if isinstance(text, str) and text.strip()]

    def record(self, position: int, searched: str | None) -> RequestedRecord | None:
        """A position with a few words. More words are used where a search needs them."""
        texts = self.texts(position)
        if not texts:
            return None
        text = next((text for text in texts if words(text).strip()), texts[0])
        if searched is None:
            excerpt = next(excerpts(text, self.hidden, EXCERPT_WORDS), None)
        else:
            lines = [(ln, content(ln)) for ln in self.searched_lines(searched)]
            original = self.facts.original(text)
            holding = {line for line, _ in lines if original.shown_in(line)}
            exact = {" ".join(text.split()) in " ".join(line.split()) for line in holding}
            if len(exact) != 1:
                return None  # a record that differs only in case could be meant as well
            sizes = range(EXCERPT_WORDS, max(EXCERPT_WORDS, len(text.split())) + 1)
            found = (part for size in sizes for part in excerpts(text, self.hidden, size))
            excerpt = next(
                (p for p in found if {ln for ln, form in lines if content(p) in form} == holding),
                None,
            )
        return None if excerpt is None else RequestedRecord(position, excerpt)

    def searched_lines(self, name: str) -> list[str]:
        return lines_of(shown_texts(self.state.snapshot[name]))


def item_at(value: Any, position: int) -> Any:
    """One item of a list in a snapshot, or None."""
    if not isinstance(value, (list, tuple)) or position >= len(value):
        return None
    return value[position]


def shows(item: Any, texts: Sequence[Original], exact: bool) -> bool:
    """Whether an item holds each of these texts as a value of its own."""
    values = set(shown_texts(item))
    return bool(texts) and all(
        text.text in values or (not exact and any(map(text.equals, values))) for text in texts
    )


# The message

OPENING = (
    "Your answer has not been returned yet. Some labels behind it have no independent check. "
    "This does not mean that a label or the answer is wrong. "
    "Please make the check below before you resubmit."
)
# Said once for all concerns. One batched call per concern is what Question D reserves for.
# The two blocks are asked for because a check inside the resubmitting block shows its results
# only after the new answer is captured. They are advice and never a condition.
REQUEST = (
    "How to check. If possible, use one reply with two code blocks.\n"
    "Block 1, the check:\n"
    "- For each numbered point, make one `{helper}` call. Give it the listed positions with their "
    "full original texts, and every category that the task allows with the task's criteria. Ask "
    "for an independent judgement of each record, returned with its position.\n"
    "- Do not give it the stored labels, the rules of your function or any hint about a record's "
    "label. Do not use your function or its tests for this second judgement.\n"
    "- Only then compare each new label with the stored one in code. Print the result for every "
    "position and report disagreements.\n"
    "- Use new variable names. Keep the original records, the labels and your answer's inputs "
    "unchanged. Do not redo the entire task.\n"
    "Block 2, after it: resubmit. You write both blocks before either one runs, so you will not "
    "see the printed results in between, but the code of block 2 can use the results of block 1.\n"
    "How you respond is your decision."
)


def describe(number: int, concern: Concern) -> str:
    """One numbered point: the behaviour, its reach, what is missing and what to check."""
    if concern.exposure.unit != UNIT:
        raise ValueError("no wording exists for this unit")
    source = f"`{concern.function}`" if concern.function else "your classifying function"
    if concern.replaced:
        source = f"an earlier definition of {source}"
    members = f"`{concern.members}`" if concern.members else "the list your filter kept"
    records = "; ".join(
        f"{record.position} {json.dumps(record.excerpt, ensure_ascii=False)}"
        for record in concern.records
    )
    where = (
        f"Full texts: same positions in `{concern.texts}`."
        if concern.same_positions
        else f"Full texts: find them in `{concern.texts}` by these words."
    )
    fallback, exposure = concern.fallback, concern.exposure
    return (
        f"{number}. {fallback.numerator} of the {fallback.denominator} labels stored as "
        f"`{concern.label_place}` came from the catch-all branch of {source} (its last `return`, "
        "used when no earlier one applied). Your filter read such labels for "
        f"{exposure.numerator} of the {exposure.denominator} distinct members of {members} that "
        "you paired. The code you ran shows no independent check of them.\n"
        f"Check only these records (zero-based positions in `{concern.labels}`, with words from "
        f"the text): {records}. {where}"
    )


def write_message(concerns: Sequence[Concern], helper: str, closing: str) -> str:
    """The complete message. Nothing is shortened to make it fit."""
    if not concerns:
        raise ValueError("a message needs at least one concern")
    points = [describe(number, concern) for number, concern in enumerate(concerns, 1)]
    return "\n\n".join([OPENING, *points, REQUEST.format(helper=helper), closing])
