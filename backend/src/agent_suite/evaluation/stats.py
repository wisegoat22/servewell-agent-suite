"""Small statistics helpers. The sets are small, so every share comes with a Wilson 95% range."""

from __future__ import annotations

import math
from statistics import median
from typing import Any


def wilson(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    if total == 0:
        return (0.0, 0.0)
    p = successes / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return (max(0.0, centre - half), min(1.0, centre + half))


def share(successes: int, total: int) -> dict[str, Any]:
    low, high = wilson(successes, total)
    return {
        "hits": successes,
        "n": total,
        "share": round(successes / total, 3) if total else None,
        "range_95": [round(low, 3), round(high, 3)],
    }


def describe(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "mean": None, "median": None, "min": None, "max": None}
    return {
        "n": len(values),
        "mean": round(sum(values) / len(values), 4),
        "median": round(median(values), 4),
        "min": round(min(values), 4),
        "max": round(max(values), 4),
    }
