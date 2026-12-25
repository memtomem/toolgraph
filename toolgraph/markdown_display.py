"""Passive Markdown display of untrusted text."""

from __future__ import annotations

import html
import json
import re
import unicodedata


def visible_controls(text: str) -> str:
    """Expose controls, format characters and separators for display only."""
    return "".join(
        json.dumps(char, ensure_ascii=True)[1:-1]
        if unicodedata.category(char) in {"Cc", "Cf", "Zl", "Zp"}
        else char
        for char in text
    )


def display(value: object) -> str:
    """Escape untrusted identifiers for passive Markdown display only."""
    text = visible_controls(json.dumps(str(value), ensure_ascii=False)[1:-1])
    return html.escape(re.sub(r"([\\`*_{}\[\]()#+.!|~-])", r"\\\1", text), quote=False)


def fenced_block(payload: str, language: str) -> str:
    """*payload* in a code fence that no backtick run inside it can close."""
    longest = max((len(run) for run in re.findall(r"`+", payload)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{payload}\n{fence}"
