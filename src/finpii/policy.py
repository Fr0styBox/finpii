"""Level policies. They are separate from the detection rules, so a change in regulation only needs a JSON edit."""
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
                raise ValueError(f"The policy has no '{key}'")
        for name, spec in data["types"].items():
            missing = _REQUIRED - spec.keys()
            if missing:
                raise ValueError(f"Policy {data['id']}: {name} is missing {sorted(missing)}")
            if spec["level"] not in (1, 2, 3):
                raise ValueError(f"Policy {data['id']}: the level of {name} must be 1, 2 or 3")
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
        """Load a JSON policy. With ``extends`` it is applied on top of a built-in policy."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if "extends" not in data:
            return cls(data)
        if "id" not in data:
            raise ValueError("The policy has no 'id'")
        return cls.builtin(data["extends"]).override(data.get("types", {}), id=data["id"])

    def override(self, types: dict[str, dict[str, Any]], id: str | None = None) -> "Policy":
        """Make a new policy that changes only some types. Changing a level sets grounds to custom."""
        data = copy.deepcopy(self.data)
        data["id"] = id or f"{self.id}+custom"
        for name, change in types.items():
            spec = {**data["types"].get(name, {"basis": []}), **change}
            spec["grounds"] = change.get("grounds", "custom")
            data["types"][name] = spec
        return Policy(data)

    def apply(self, e: Entity) -> bool:
        """Fill in the level details. Returns False if the policy does not have the type."""
        spec = self.types.get(e.type)
        if spec is None:
            return False
        e.label, e.level, e.category = spec["label"], spec["level"], spec["category"]
        e.basis, e.grounds = tuple(spec["basis"]), spec["grounds"]
        return True
