from __future__ import annotations

import json
from pathlib import Path

_DATA_FILE = Path(__file__).resolve().parent / "data" / "countries_zh.json"


def load_country_names_zh() -> dict[str, str]:
    data = json.loads(_DATA_FILE.read_text(encoding="utf-8"))
    return {code.lower(): name for code, name in data.items()}
