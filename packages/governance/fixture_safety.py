"""Conservative screening for regression fixtures. Human review remains required."""
import json
import re
from fastapi import HTTPException

PATTERNS = (
    re.compile(r"(?i)(?:bearer\s+|(?:api[_-]?key|password|passwd|secret|access[_-]?token)\s*[:=：]\s*)\S{6,}"),
    re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|lsv2_[A-Za-z0-9_]{16,})\b"),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),
)


def check_fixture(value):
    def sensitive_key(item):
        if isinstance(item, dict):
            return any((re.fullmatch(r"(?i)(?:api[_-]?key|password|passwd|secret|access[_-]?token|authorization)", str(k))
                        and bool(v)) or sensitive_key(v) for k, v in item.items())
        if isinstance(item, (list, tuple)):
            return any(sensitive_key(v) for v in item)
        return False
    raw = json.dumps(value, ensure_ascii=False)
    if sensitive_key(value) or any(pattern.search(raw) for pattern in PATTERNS):
        raise HTTPException(422, "样本含疑似凭据或个人信息，请脱敏后再保存或回归")
