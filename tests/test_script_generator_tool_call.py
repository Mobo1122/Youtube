"""_call_anthropic_with_tool on current models (Sonnet 5.5 rejects forced tool_choice)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.script_generator import ScriptGenerator

SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]}


def _msg(*blocks, stop_reason="tool_use"):
    return SimpleNamespace(
        content=list(blocks),
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=10, output_tokens=5),
    )


def _tool_use(name="emit_script", data=None):
    return SimpleNamespace(type="tool_use", name=name, input=data or {"title": "T"})


def _text(t="Here is your script."):
    return SimpleNamespace(type="text", text=t)


@pytest.fixture
def gen(base_config):
    g = ScriptGenerator(base_config)
    g.client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock()))
    return g


async def test_does_not_force_tool_choice_and_turns_thinking_off(gen):
    gen.client.messages.create.return_value = _msg(_tool_use())

    await gen._call_anthropic_with_tool("prompt", "emit_script", SCHEMA)

    kwargs = gen.client.messages.create.call_args.kwargs
    assert kwargs["tool_choice"] == {"type": "auto"}
    assert kwargs["thinking"] == {"type": "between_tools"}
    # The prompt must tell the model which tool to call, since it isn't forced.
    assert "emit_script" in kwargs["messages"][0]["content"]


async def test_returns_tool_input(gen):
    gen.client.messages.create.return_value = _msg(_text("ok"), _tool_use(data={"title": "Alexandria"}))

    assert await gen._call_anthropic_with_tool("p", "emit_script", SCHEMA) == {"title": "Alexandria"}


async def test_retries_once_when_model_answers_in_text(gen):
    gen.client.messages.create.side_effect = [
        _msg(_text(), stop_reason="end_turn"),
        _msg(_tool_use(data={"title": "Second try"})),
    ]

    result = await gen._call_anthropic_with_tool("p", "emit_script", SCHEMA)

    assert result == {"title": "Second try"}
    assert gen.client.messages.create.call_count == 2


async def test_raises_after_retry_also_misses_tool(gen):
    gen.client.messages.create.return_value = _msg(_text(), stop_reason="end_turn")

    with pytest.raises(RuntimeError, match="tool_use"):
        await gen._call_anthropic_with_tool("p", "emit_script", SCHEMA)
    assert gen.client.messages.create.call_count == 2
