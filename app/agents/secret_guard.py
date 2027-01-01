import re
from typing import Dict, List, Tuple

SECRET_PATTERNS: List[Tuple[str, re.Pattern, int]] = [
    ("Groq API Key", re.compile(r"\b(gsk_[A-Za-z0-9]{20,})\b"), 1),
    (
        "OpenAI / Secret API Key",
        re.compile(r"\b(sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,})\b"),
        1,
    ),
    ("Google / Gemini API Key", re.compile(r"\b(AIza[0-9A-Za-z_-]{30,45})\b"), 1),
    (
        "GitHub Token",
        re.compile(
            r"\b((?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{20,}))\b"
        ),
        1,
    ),
    ("AWS Access Key", re.compile(r"\b(AKIA[0-9A-Z]{16})\b"), 1),
    (
        "JWT Token",
        re.compile(
            r"\b(eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})\b"
        ),
        1,
    ),
    (
        "Private Key",
        re.compile(r"(-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----)"),
        1,
    ),
    (
        "Password Assignment",
        re.compile(
            r"(?i)\b(?:password|passwd|pwd|db_pass|secret_key)\s*[:=]\s*['\"]?([^\s'\",;]{6,})['\"]?"
        ),
        1,
    ),
]

_PLACEHOLDER_MARKERS = (
    "example",
    "your_",
    "your-",
    "replace_me",
    "changeme",
    "placeholder",
    "xxxx",
    "****",
    "<",
    ">",
)

_GENERIC_VALUES = {"password", "passwd", "secret", "token", "changeme", "none", "null"}


def _is_placeholder(value: str) -> bool:
    low = value.lower()
    if low in _GENERIC_VALUES:
        return True
    return any(marker in low for marker in _PLACEHOLDER_MARKERS)


def _mask_secret(value: str) -> str:
    if len(value) <= 6:
        return "*" * len(value)
    stars = "*" * min(len(value) - 5, 8)
    return f"{value[:3]}{stars}{value[-2:]}"


def scan_message_for_secrets(text: str) -> Dict:
    """Fast local regex scan. Returns labels + masked preview without logging raw secrets."""
    if not text:
        return {"has_secrets": False, "labels": [], "masked_preview": ""}

    labels: List[str] = []
    matched_values: List[str] = []

    for label, pattern, group_idx in SECRET_PATTERNS:
        for match in pattern.finditer(text):
            secret_val = match.group(group_idx)
            if label == "Password Assignment" and _is_placeholder(secret_val):
                continue
            if label not in labels:
                labels.append(label)
            if secret_val not in matched_values:
                matched_values.append(secret_val)

    if not labels:
        return {"has_secrets": False, "labels": [], "masked_preview": text}

    masked_preview = text
    for val in sorted(matched_values, key=len, reverse=True):
        masked_preview = masked_preview.replace(val, _mask_secret(val))

    return {
        "has_secrets": True,
        "labels": labels,
        "masked_preview": masked_preview,
    }
