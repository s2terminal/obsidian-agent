from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from reader import summarizer as summarizer_module
from reader.summarizer import (
    SELECTOR_INSTRUCTION,
    SUMMARY_FORMAT_RESPONSE_FORMAT,
    _summary_writer_instruction,
    describe_summary_error,
    forced_summary_format,
    select_summary_format,
    summarize,
)


def _completion(text: str | None):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


def make_client(*texts: str | None) -> SimpleNamespace:
    """chat.completions.create が texts を順に返す偽の OpenAI クライアントを作る。"""
    create = AsyncMock(side_effect=[_completion(t) for t in texts])
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def _calls(client) -> list[dict]:
    return [call.kwargs for call in client.chat.completions.create.await_args_list]


def _message(call: dict, role: str) -> str:
    return next(m["content"] for m in call["messages"] if m["role"] == role)


class TestWriterInstruction:
    def test_switches_to_single_sentence_prompt(self):
        instruction = _summary_writer_instruction('{"summary_format": "single_sentence"}')

        assert "140文字以内の一文" in instruction
        assert "3〜5個の箇条書き" not in instruction

    def test_switches_to_bullet_list_prompt(self):
        instruction = _summary_writer_instruction("bullet_list")

        assert "3〜5個の箇条書き" in instruction
        assert "140文字以内の一文" not in instruction

    def test_unknown_format_falls_back_to_bullet_list(self):
        instruction = _summary_writer_instruction(None)

        assert "判定できなかった" in instruction
        assert "3〜5個の箇条書き" in instruction


class TestSelectSummaryFormat:
    async def test_requests_structured_output(self):
        client = make_client('{"summary_format": "single_sentence"}')

        result = await select_summary_format(client, "記事")

        assert result == "single_sentence"
        call = _calls(client)[0]
        assert call["response_format"] == SUMMARY_FORMAT_RESPONSE_FORMAT
        assert call["extra_body"] == {"provider": {"require_parameters": True}}
        assert _message(call, "system") == SELECTOR_INSTRUCTION

    async def test_returns_none_for_unparsable_response(self):
        client = make_client("わかりません")

        assert await select_summary_format(client, "記事") is None


class TestSummarize:
    async def test_returns_text(self):
        client = make_client('{"summary_format": "bullet_list"}', "- 要約ポイント1\n- 要約ポイント2")

        result = await summarize(client, "Test Title", "Test content body")

        assert "要約ポイント1" in result
        assert "要約ポイント2" in result

    async def test_writer_uses_selected_format(self):
        client = make_client('{"summary_format": "single_sentence"}', "一文要約")

        await summarize(client, "Title", "Content")

        writer_call = _calls(client)[1]
        assert "140文字以内の一文" in _message(writer_call, "system")
        assert "response_format" not in writer_call

    async def test_strips_whitespace(self):
        client = make_client('{"summary_format": "single_sentence"}', "  - 要約  ")

        result = await summarize(client, "Title", "Content")

        assert result == "- 要約"

    async def test_none_content_becomes_empty_string(self):
        client = make_client('{"summary_format": "single_sentence"}', None)

        assert await summarize(client, "Title", "Content") == ""

    async def test_uses_reader_model_env(self, monkeypatch):
        monkeypatch.setenv("READER_MODEL", "anthropic/claude-test")
        client = make_client('{"summary_format": "single_sentence"}', "要約")

        await summarize(client, "Title", "Content")

        assert all(call["model"] == "anthropic/claude-test" for call in _calls(client))

    async def test_sends_title_and_content_to_llm(self):
        client = make_client('{"summary_format": "single_sentence"}', "- 要約")

        await summarize(client, "My Title", "My content body")

        calls = _calls(client)
        assert len(calls) == 2
        for call in calls:
            assert "My Title" in _message(call, "user")
            assert "My content body" in _message(call, "user")

    async def test_truncates_content_at_8000_chars(self):
        client = make_client('{"summary_format": "single_sentence"}', "- 要約")

        await summarize(client, "Title", "x" * 10000)

        for call in _calls(client):
            text = _message(call, "user")
            assert "x" * 8000 in text
            assert "x" * 8001 not in text

    async def test_excerpt_uses_excerpt_prompt(self):
        client = make_client("- 抜粋要約")

        await summarize(client, "Title", "Excerpt", importance="high", content_kind="excerpt")

        assert "抜粋要約アシスタント" in _message(_calls(client)[0], "system")

    async def test_omits_trace_name_without_langfuse(self, monkeypatch):
        monkeypatch.setattr(summarizer_module, "_use_langfuse", False)
        client = make_client('{"summary_format": "single_sentence"}', "要約")

        await summarize(client, "Title", "Content")

        assert all("name" not in call for call in _calls(client))


class TestForcedSummaryFormat:
    def test_high_forces_bullet_list(self):
        assert forced_summary_format("high") == "bullet_list"

    def test_low_forces_single_sentence(self):
        assert forced_summary_format("low") == "single_sentence"

    def test_normal_returns_none(self):
        assert forced_summary_format("normal") is None

    def test_unknown_or_missing_returns_none(self):
        assert forced_summary_format("urgent") is None
        assert forced_summary_format(None) is None


class TestSummarizeWithImportance:
    async def test_low_importance_skips_selector(self):
        client = make_client("短い一文要約")

        result = await summarize(client, "Title", "Content", importance="low")

        assert result == "短い一文要約"
        calls = _calls(client)
        assert len(calls) == 1
        assert "140文字以内の一文" in _message(calls[0], "system")

    async def test_high_importance_skips_selector(self):
        client = make_client("- 詳細1\n- 詳細2")

        result = await summarize(client, "Title", "Content", importance="high")

        assert "詳細1" in result
        calls = _calls(client)
        assert len(calls) == 1
        assert "3〜5個の箇条書き" in _message(calls[0], "system")

    async def test_normal_importance_runs_selector(self):
        client = make_client('{"summary_format": "bullet_list"}', "- 要約")

        await summarize(client, "Title", "Content", importance="normal")

        assert len(_calls(client)) == 2


class TestDescribeSummaryError:
    def test_includes_status_code(self):
        exc = RuntimeError("secret input")
        exc.status_code = 429

        assert describe_summary_error(exc) == "RuntimeError 429"
