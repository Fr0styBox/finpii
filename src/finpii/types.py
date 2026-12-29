from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable


class Status(str, Enum):
    CONFIRMED = "confirmed"  # enough evidence from format, check digit or context
    SUSPECTED = "suspected"  # needs a person or an LLM to check
    REJECTED = "rejected"    # the LLM judged it not to be personal data (kept, not deleted)


@dataclass
class Entity:
    type: str
    start: int
    end: int
    # left out of repr so that the original text does not leak into logs or error messages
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
        """Level of the document: the highest one found (smallest number). Suspected items do not count."""
        return min((e.level for e in self.confirmed if e.level), default=None)

    @property
    def potential_level(self) -> int | None:
        """Level of the document if every suspected item turned out to be right."""
        return min((e.level for e in self.entities if e.level), default=None)

    def redact(self, levels: Iterable[int] = (1, 2, 3), include_suspected: bool = True) -> str:
        """Replace what was found with ``[label]``. This cannot be undone."""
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
