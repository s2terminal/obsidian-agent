from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from reader import summarizer as summarizer_module
from reader.summarizer import (
    SUMMARY_FORMAT_QUESTION,
    _summary_writer_instruction,
    describe_summary_error,
    forced_summary_format,
    select_summary_format,
    summarize,
)


def _completion(text: str | None):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


def _decision(choice: str) -> dict:
    return {"answers": {"summary_format": {"type": "choice", "choice": choice, "confidence": 0.9}}}


def make_client(*texts: str | None, decision: object = None) -> SimpleNamespace:
    """偽の OpenAI クライアントを作る。

    chat.completions.create は texts を順に返し、post（Decisions API）は decision を返す。
    """
    create = AsyncMock(side_effect=[_completion(t) for t in texts])
    post = AsyncMock(return_value=decision)
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)), post=post)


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
    async def test_calls_decisions_api(self, monkeypatch):
        monkeypatch.delenv("READER_DECISION_MODEL", raising=False)
        client = make_client(decision=_decision("single_sentence"))

        result = await select_summary_format(client, "My Title", "My content")

        assert result == "single_sentence"
        args, kwargs = client.post.await_args
        assert args == ("/decisions",)
        assert kwargs["cast_to"] is object
        assert kwargs["body"] == {
            "model": "google/gemini-decision-2",
            "state": {"title": "My Title", "content": "My content"},
            "questions": {"summary_format": SUMMARY_FORMAT_QUESTION},
        }
        client.chat.completions.create.assert_not_awaited()

    async def test_uses_decision_model_env(self, monkeypatch):
        monkeypatch.setenv("READER_DECISION_MODEL", "google/gemini-decision-1")
        client = make_client(decision=_decision("bullet_list"))

        assert await select_summary_format(client, "Title", "Content") == "bullet_list"
        assert client.post.await_args.kwargs["body"]["model"] == "google/gemini-decision-1"

    async def test_truncates_content_at_8000_chars(self):
        client = make_client(decision=_decision("bullet_list"))

        await select_summary_format(client, "Title", "x" * 10000)

        assert client.post.await_args.kwargs["body"]["state"]["content"] == "x" * 8000

    @pytest.mark.parametrize(
        "response",
        [
            {"answers": {"summary_format": {"type": "refusal"}}},
            {"answers": {"summary_format": {"type": "choice", "choice": "other"}}},
            {"answers": {}},
            {},
            None,
        ],
    )
    async def test_returns_none_for_unusable_response(self, response):
        client = make_client(decision=response)

        assert await select_summary_format(client, "Title", "Content") is None


class TestSummarize:
    async def test_returns_text(self):
        client = make_client("- 要約ポイント1\n- 要約ポイント2", decision=_decision("bullet_list"))

        result = await summarize(client, "Test Title", "Test content body")

        assert "要約ポイント1" in result
        assert "要約ポイント2" in result

    async def test_writer_uses_selected_format(self):
        client = make_client("一文要約", decision=_decision("single_sentence"))

        await summarize(client, "Title", "Content")

        writer_call = _calls(client)[0]
        assert "140文字以内の一文" in _message(writer_call, "system")
        assert "response_format" not in writer_call

    async def test_strips_whitespace(self):
        client = make_client("  - 要約  ", decision=_decision("single_sentence"))

        result = await summarize(client, "Title", "Content")

        assert result == "- 要約"

    async def test_none_content_becomes_empty_string(self):
        client = make_client(None, decision=_decision("single_sentence"))

        assert await summarize(client, "Title", "Content") == ""

    async def test_uses_reader_model_env(self, monkeypatch):
        monkeypatch.setenv("READER_MODEL", "anthropic/claude-test")
        client = make_client("要約", decision=_decision("single_sentence"))

        await summarize(client, "Title", "Content")

        assert all(call["model"] == "anthropic/claude-test" for call in _calls(client))

    async def test_sends_title_and_content_to_llm(self):
        client = make_client("- 要約", decision=_decision("single_sentence"))

        await summarize(client, "My Title", "My content body")

        calls = _calls(client)
        assert len(calls) == 1
        assert "My Title" in _message(calls[0], "user")
        assert "My content body" in _message(calls[0], "user")
        assert client.post.await_args.kwargs["body"]["state"] == {"title": "My Title", "content": "My content body"}

    async def test_truncates_content_at_8000_chars(self):
        client = make_client("- 要約", decision=_decision("single_sentence"))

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
        client = make_client("要約", decision=_decision("single_sentence"))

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
        client.post.assert_not_awaited()
        calls = _calls(client)
        assert len(calls) == 1
        assert "140文字以内の一文" in _message(calls[0], "system")

    async def test_high_importance_skips_selector(self):
        client = make_client("- 詳細1\n- 詳細2")

        result = await summarize(client, "Title", "Content", importance="high")

        assert "詳細1" in result
        client.post.assert_not_awaited()
        calls = _calls(client)
        assert len(calls) == 1
        assert "3〜5個の箇条書き" in _message(calls[0], "system")

    async def test_normal_importance_runs_selector(self):
        client = make_client("- 要約", decision=_decision("bullet_list"))

        await summarize(client, "Title", "Content", importance="normal")

        client.post.assert_awaited_once()
        assert len(_calls(client)) == 1


class TestDescribeSummaryError:
    def test_includes_status_code(self):
        exc = RuntimeError("secret input")
        exc.status_code = 429

        assert describe_summary_error(exc) == "RuntimeError 429"
