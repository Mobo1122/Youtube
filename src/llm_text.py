"""Helpers for reading Claude Messages API responses."""
from __future__ import annotations

# Claude Sonnet 5.5 can return thinking blocks before the answer, so
# ``content[0].text`` is not safe; join every text block instead.
# Sending this disables thinking on Sonnet 5.5 (``{"type": "disabled"}`` is a
# 400 there). Use it for short structured calls that must not spend their
# max_tokens on reasoning.
THINKING_OFF = {"type": "between_tools"}


def response_text(message) -> str:
    return "".join(
        getattr(block, "text", "") for block in message.content
        if getattr(block, "type", None) == "text"
    )
