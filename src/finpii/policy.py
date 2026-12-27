"""등급 정책. 탐지 규칙과 분리되어 있어 규정이 바뀌면 JSON만 고치면 된다."""
from __future__ import annotations

import copy
import json
from importlib import resources
from pathlib import Path
from typing import Any

from .types import Entity

_REQUIRED = {"label", "level", "category", "basis", "grounds"}


class Policy:
    def __init__(self, data: dict[str, Any]):
        for key in ("id", "types"):
            if key not in data:
                raise ValueError(f"정책에 '{key}' 항목이 없습니다")
        for name, spec in data["types"].items():
            missing = _REQUIRED - spec.keys()
            if missing:
                raise ValueError(f"정책 {data['id']}의 {name}에 {sorted(missing)} 항목이 없습니다")
            if spec["level"] not in (1, 2, 3):
                raise ValueError(f"정책 {data['id']}의 {name}: 등급은 1, 2, 3 중 하나여야 합니다")
        self.data = data
        self.id: str = data["id"]
        self.language: str = data.get("language", "ko")
        self.types: dict[str, dict[str, Any]] = data["types"]

    @classmethod
    def builtin(cls, name: str = "kr") -> "Policy":
        path = resources.files("finpii") / "policies" / f"{name}.json"
        return cls(json.loads(path.read_text(encoding="utf-8")))

    @classmethod
    def load(cls, path: str | Path) -> "Policy":
        """JSON 정책을 읽는다. ``extends``가 있으면 내장 정책 위에 덮어쓴다."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if "extends" not in data:
            return cls(data)
        if "id" not in data:
            raise ValueError("정책에 'id' 항목이 없습니다")
        return cls.builtin(data["extends"]).override(data.get("types", {}), id=data["id"])

    def override(self, types: dict[str, dict[str, Any]], id: str | None = None) -> "Policy":
        """일부 유형만 바꾼 새 정책을 만든다. 등급을 바꾸면 grounds는 custom이 된다."""
        data = copy.deepcopy(self.data)
        data["id"] = id or f"{self.id}+custom"
        for name, change in types.items():
            spec = {**data["types"].get(name, {"basis": []}), **change}
            spec["grounds"] = change.get("grounds", "custom")
            data["types"][name] = spec
        return Policy(data)

    def apply(self, e: Entity) -> bool:
        """등급 정보를 채운다. 정책에 없는 유형이면 False."""
        spec = self.types.get(e.type)
        if spec is None:
            return False
        e.label, e.level, e.category = spec["label"], spec["level"], spec["category"]
        e.basis, e.grounds = tuple(spec["basis"]), spec["grounds"]
        return True
