from __future__ import annotations

import json
from pathlib import Path
from typing import Any, TypeVar

from .models import JsonModel


T = TypeVar("T", bound=JsonModel)


def ensure_parent(path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def read_json(path: str | Path, default: Any = None) -> Any:
    target = Path(path)
    if not target.exists():
        return default
    return json.loads(target.read_text(encoding="utf-8"))


def write_json(path: str | Path, data: Any) -> Path:
    target = ensure_parent(path)
    target.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


def load_model(path: str | Path, cls: type[T]) -> T:
    return cls.from_dict(read_json(path, default={}))


def save_model(path: str | Path, model: JsonModel) -> Path:
    return write_json(path, model.to_dict())
