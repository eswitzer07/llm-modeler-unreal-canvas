"""Remove secrets from text that might be logged, shown on a card, or written into a job folder.

Stdlib only. This module never reads the keychain; callers pass secret values in, or the shapes below
match common key formats on their own.
"""
from __future__ import annotations

import re

ENV_NAMES = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY")

# Shapes that are secrets even when the exact value was not handed in.
_SHAPES = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"sk-proj-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-+/=]{12,}", re.IGNORECASE),
    re.compile(r"(?i)(api[_-]?key|x-api-key|authorization|access[_-]?token)\s*[:=]\s*\S+"),
    re.compile(
        r'(?i)"(?:api[_-]?key|x-api-key|authorization|access[_-]?token|secret|password)"\s*:\s*"[^"]*"'
    ),
)

_SECRET_KEY_PARTS = ("token", "secret", "password", "api_key", "apikey", "authorization", "credential")


def secret_key(key: str) -> bool:
    lowered = key.lower().replace("-", "_")
    return any(part in lowered for part in _SECRET_KEY_PARTS)


def env_secrets() -> list[str]:
    import os
    found = []
    for name in ENV_NAMES:
        value = os.environ.get(name) or ""
        if len(value) >= 8:
            found.append(value)
    return found


def redact(text: str, secrets: list[str] | None = None) -> str:
    """Replace known secret values and common key shapes. Safe on empty or non-string input."""
    if not isinstance(text, str) or not text:
        return "" if not isinstance(text, str) else text
    cleaned = text
    values = secrets if secrets is not None else env_secrets()
    for secret in sorted({item for item in values if isinstance(item, str) and len(item) >= 8}, key=len, reverse=True):
        if secret in cleaned:
            cleaned = cleaned.replace(secret, "[redacted]")
    for pattern in _SHAPES:
        cleaned = pattern.sub("[redacted]", cleaned)
    return cleaned


def redact_mapping(value, secrets: list[str] | None = None):
    """Copy JSON-like data with secret strings removed and secret-looking keys dropped."""
    if isinstance(value, str):
        return redact(value, secrets)
    if isinstance(value, list):
        return [redact_mapping(item, secrets) for item in value]
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if secret_key(str(key)):
                continue
            out[str(key)] = redact_mapping(item, secrets)
        return out
    return value
