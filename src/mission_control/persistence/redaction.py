"""Secret-looking keys and values removed, and size bounded, before anything is stored or traced."""
from __future__ import annotations

import math
import re

SECRET_KEY = re.compile(r"((?:^|[_-])token$|api[_-]?key|secret|password|passwd|authori[sz]ation|bearer|cookie|credential(?!_env))",
                        re.I)
SECRET_VALUE = re.compile(r"(Bearer\s+\S+|sk-[A-Za-z0-9_-]{8,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+)")
MAX_STRING = 4000


def redact(value, *, depth=0):
    """Remove secret-looking keys and values; bound size. Applied to every input/output before it is stored."""
    if depth > 12:
        return "[TRUNCATED_DEPTH]"
    if isinstance(value, dict):
        return {str(k): "[REDACTED]" if SECRET_KEY.search(str(k)) else redact(v, depth=depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        items = [redact(v, depth=depth + 1) for v in value[:200]]
        return items + ([f"[{len(value) - 200} MORE ITEMS]"] if len(value) > 200 else [])
    if isinstance(value, str):
        cleaned = SECRET_VALUE.sub("[REDACTED]", value)
        return cleaned if len(cleaned) <= MAX_STRING else cleaned[:MAX_STRING] + f"...[{len(cleaned)} chars]"
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact(str(value), depth=depth + 1)
