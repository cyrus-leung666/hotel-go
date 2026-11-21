from __future__ import annotations

from pathlib import Path

import yaml

from .models import Scenario


def load_suite(path: str | Path) -> list[Scenario]:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"scenario suite not found: {path}")
    files = sorted(path.glob("*.yaml")) if path.is_dir() else [path]
    scenarios: list[Scenario] = []
    for file in files:
        data = yaml.safe_load(file.read_text(encoding="utf-8")) or []
        if not isinstance(data, list):
            raise ValueError(f"scenario file must contain a list: {file}")
        for item in data:
            scenarios.append(Scenario(**item))
    if not scenarios:
        raise ValueError(f"no scenarios found in {path}")
    return scenarios
