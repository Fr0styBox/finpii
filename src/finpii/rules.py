from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass
from typing import Callable, Iterator, NamedTuple, Sequence

_SENTENCE_END = re.compile(r"[.!?。](?=\s)|\n")


class Match(NamedTuple):
    type: str
    start: int
    end: int
    confirmed: bool
    reason: str
    priority: int


class Context:
    """What a check function uses to look around a candidate."""

    def __init__(self, text: str, start: int, end: int, identities: Sequence[tuple[int, int]]):
        self.text, self.start, self.end, self.identities = text, start, end, identities

    def before(self, n: int) -> str:
        """The n characters just before it, on the same line."""
        return self.text[max(0, self.start - n):self.start].rsplit("\n", 1)[-1]

    def after(self, n: int) -> str:
        return self.text[self.end:self.end + n].split("\n", 1)[0]

    def near_identity(self, distance: int = 200) -> bool:
        # identities do not overlap and are sorted, so the last one within the limit is the nearest.
        i = bisect_right(self.identities, (self.end + distance, float("inf")))
        return i > 0 and self.start <= self.identities[i - 1][1] + distance

    def sentence(self) -> tuple[int, int]:
        """Start and end of the sentence it is in. A new line also ends a sentence."""
        first = max(0, self.start - 300)
        start = max((m.end() for m in _SENTENCE_END.finditer(self.text, first, self.start)), default=first)
        end = _SENTENCE_END.search(self.text, self.end, self.end + 300)
        return start, end.start() if end else min(len(self.text), self.end + 300)

    def identity_in_sentence(self) -> bool:
        start, end = self.sentence()
        i = bisect_right(self.identities, (end, -1))
        return i > 0 and self.identities[i - 1][1] > start


# returns (confirmed?, reason), or None if it is not personal data
Check = Callable[[re.Match, Context], "tuple[bool, str] | None"]


@dataclass(frozen=True)
class Rule:
    """One pattern. If it has a group named ``v``, only that part is the value."""
    type: str
    pattern: re.Pattern
    check: Check
    priority: int = 50
    needs_identity: bool = False

    def find(self, text: str, identities: Sequence[tuple[int, int]]) -> Iterator[Match]:
        group = "v" if "v" in self.pattern.groupindex else 0
        for m in self.pattern.finditer(text):
            start, end = m.span(group)
            if start == end:
                continue
            verdict = self.check(m, Context(text, start, end, identities))
            if verdict:
                yield Match(self.type, start, end, verdict[0], verdict[1], self.priority)
