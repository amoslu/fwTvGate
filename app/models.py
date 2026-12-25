from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def channel_status(disabled: bool, streams: Sequence[Mapping[str, Any]]) -> str:
    if disabled:
        return "disabled"
    active = [s for s in streams if not s["disabled"]]
    if any(s["ever_ok"] and s["status"] == "ok" for s in active):
        return "ok"
    if any(s["status"] == "failed" for s in active):
        return "failed"
    return "unknown"
