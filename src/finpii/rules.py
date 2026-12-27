from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass
from typing import Callable, Iterator, NamedTuple, Sequence


class Match(NamedTuple):
    type: str
    start: int
    end: int
    confirmed: bool
    reason: str
    priority: int


class Context:
    """검증 함수가 후보 주변을 볼 때 쓴다."""

    def __init__(self, text: str, start: int, end: int, identities: Sequence[tuple[int, int]]):
        self.text, self.start, self.end, self.identities = text, start, end, identities

    def before(self, n: int) -> str:
        """같은 줄에서 바로 앞 n글자."""
        return self.text[max(0, self.start - n):self.start].rsplit("\n", 1)[-1]

    def after(self, n: int) -> str:
        return self.text[self.end:self.end + n].split("\n", 1)[0]

    def near_identity(self, distance: int = 200) -> bool:
        # identities는 겹치지 않고 위치 순이라, 뒤쪽 한계 안의 마지막 항목이 가장 가깝다.
        i = bisect_right(self.identities, (self.end + distance, float("inf")))
        return i > 0 and self.start <= self.identities[i - 1][1] + distance


# (확정 여부, 이유)를 돌려주거나, 개인정보가 아니면 None
Check = Callable[[re.Match, Context], "tuple[bool, str] | None"]


@dataclass(frozen=True)
class Rule:
    """패턴 하나. 이름이 ``v``인 그룹이 있으면 그 부분만 값으로 본다."""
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
