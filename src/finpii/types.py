from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable


class Status(str, Enum):
    CONFIRMED = "confirmed"  # 형식·검증값·문맥 근거가 충분함
    SUSPECTED = "suspected"  # 사람이나 LLM의 확인이 필요함
    REJECTED = "rejected"    # LLM이 개인정보가 아니라고 판단함 (지우지 않고 남겨 둠)


@dataclass
class Entity:
    type: str
    start: int
    end: int
    # repr에서 제외: 로그나 예외 메시지로 원문이 새지 않게 한다.
    text: str = field(repr=False)
    status: Status
    reason: str
    source: str = "rule"
    label: str = ""
    level: int | None = None
    category: str = ""
    basis: tuple[str, ...] = ()
    grounds: str = ""

    def to_dict(self, include_text: bool = False) -> dict[str, Any]:
        d: dict[str, Any] = {
            "type": self.type, "label": self.label, "level": self.level,
            "category": self.category, "status": self.status.value,
            "start": self.start, "end": self.end, "reason": self.reason,
            "source": self.source, "basis": list(self.basis), "grounds": self.grounds,
        }
        if include_text:
            d["text"] = self.text
        return d


@dataclass
class Result:
    text: str = field(repr=False)
    entities: list[Entity]
    policy_id: str
    rejected: list[Entity] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def confirmed(self) -> list[Entity]:
        return [e for e in self.entities if e.status is Status.CONFIRMED]

    @property
    def suspected(self) -> list[Entity]:
        return [e for e in self.entities if e.status is Status.SUSPECTED]

    @property
    def level(self) -> int | None:
        """문서 등급. 등급이 섞이면 가장 높은(숫자가 작은) 등급을 따른다. 의심 항목은 제외."""
        return min((e.level for e in self.confirmed if e.level), default=None)

    @property
    def potential_level(self) -> int | None:
        """의심 항목이 모두 맞다고 가정했을 때의 문서 등급."""
        return min((e.level for e in self.entities if e.level), default=None)

    def redact(self, levels: Iterable[int] = (1, 2, 3), include_suspected: bool = True) -> str:
        """찾은 값을 ``[라벨]``로 바꾼다. 되돌릴 수 없다."""
        wanted = set(levels)
        out, pos = [], 0
        for e in self.entities:
            if e.level not in wanted or (e.status is Status.SUSPECTED and not include_suspected):
                continue
            out += [self.text[pos:e.start], f"[{e.label}]"]
            pos = e.end
        return "".join(out) + self.text[pos:]

    def to_dict(self, include_text: bool = False) -> dict[str, Any]:
        return {
            "policy": self.policy_id, "level": self.level, "potential_level": self.potential_level,
            "entities": [e.to_dict(include_text) for e in self.entities],
            "rejected": [e.to_dict(include_text) for e in self.rejected],
            "warnings": self.warnings,
        }
