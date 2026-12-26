from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from reader import summarizer as summarizer_module
from reader.config import DEFAULT_DECISION_MODEL
from reader.summarizer import (
    IMPORTANCE_QUESTION,
    _summary_writer_instruction,
    describe_summary_error,
    forced_summary_format,
    judge_importance,
    summarize,
    summary_format_for_importance,
)


def _completion(text: str | None):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


def _decision(score: float) -> dict:
    """Decisions API の score 型の回答。score は criteria の添字（0〜4）の期待値。"""
    return {"answers": {"importance": {"type": "score", "score": score, "confidence": 0.9}}}


# 重要度 2（一文）と 4（箇条書き）になる回答
LOW = _decision(1.0)
HIGH = _decision(3.0)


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


class TestJudgeImportance:
    async def test_calls_decisions_api(self, monkeypatch):
        monkeypatch.delenv("READER_DECISION_MODEL", raising=False)
        client = make_client(decision=_decision(2.2))

        result = await judge_importance(client, "My Title", "My content")

        assert result == 3
        args, kwargs = client.post.await_args
        assert args == ("/decisions",)
        assert kwargs["cast_to"] is object
        assert kwargs["body"] == {
            "model": DEFAULT_DECISION_MODEL,
            "state": {"title": "My Title", "content": "My content"},
            "questions": {"importance": IMPORTANCE_QUESTION},
        }
        client.chat.completions.create.assert_not_awaited()

    def test_question_has_five_levels(self):
        assert IMPORTANCE_QUESTION["type"] == "score"
        assert len(IMPORTANCE_QUESTION["criteria"]) == 5

    async def test_uses_decision_model_env(self, monkeypatch):
        monkeypatch.setenv("READER_DECISION_MODEL", "google/gemini-decision-1")
        client = make_client(decision=HIGH)

        await judge_importance(client, "Title", "Content")

        assert client.post.await_args.kwargs["body"]["model"] == "google/gemini-decision-1"

    async def test_truncates_content_at_8000_chars(self):
        client = make_client(decision=HIGH)

        await judge_importance(client, "Title", "x" * 10000)

        assert client.post.await_args.kwargs["body"]["state"]["content"] == "x" * 8000

    async def test_uses_most_probable_level(self):
        # 期待値（score）は 2.1 で四捨五入すると 3 だが、最も確率が高いのは添字 3（重要度 4）
        answer = {
            "type": "score",
            "score": 2.1,
            "probabilities": {"0": 0.17, "1": 0.05, "2": 0.30, "3": 0.48, "4": 0.0},
        }
        client = make_client(decision={"answers": {"importance": answer}})

        assert await judge_importance(client, "Title", "Content") == 4

    async def test_tie_picks_lower_level(self):
        answer = {"type": "score", "score": 1.5, "probabilities": {"1": 0.5, "2": 0.5}}
        client = make_client(decision={"answers": {"importance": answer}})

        assert await judge_importance(client, "Title", "Content") == 2

    @pytest.mark.parametrize("probabilities", [None, {}, {"x": 0.9}, {"1": "0.9"}, {"1": True}])
    async def test_falls_back_to_score_without_usable_probabilities(self, probabilities):
        answer = {"type": "score", "score": 3.0, "probabilities": probabilities}
        client = make_client(decision={"answers": {"importance": answer}})

        assert await judge_importance(client, "Title", "Content") == 4

    @pytest.mark.parametrize(
        ("score", "expected"),
        [(0, 1), (0.49, 1), (0.5, 2), (1.5, 3), (2.5, 4), (3.49, 4), (4, 5), (-1, 1), (9, 5)],
    )
    async def test_converts_score_to_level(self, score, expected):
        client = make_client(decision=_decision(score))

        assert await judge_importance(client, "Title", "Content") == expected

    @pytest.mark.parametrize(
        "response",
        [
            {"answers": {"importance": {"type": "refusal"}}},
            {"answers": {"importance": {"type": "score", "score": "3"}}},
            {"answers": {"importance": {"type": "score", "score": True}}},
            {"answers": {"importance": {"type": "choice", "choice": "3"}}},
            {"answers": {}},
            {},
            None,
        ],
    )
    async def test_returns_none_for_unusable_response(self, response):
        client = make_client(decision=response)

        assert await judge_importance(client, "Title", "Content") is None


class TestSummaryFormatForImportance:
    @pytest.mark.parametrize(("importance", "expected"), [
        (1, "single_sentence"),
        (2, "single_sentence"),
        (3, "bullet_list"),
        (4, "bullet_list"),
        (5, "bullet_list"),
        (None, None),
    ])
    def test_two_or_less_is_single_sentence(self, importance, expected):
        assert summary_format_for_importance(importance) == expected


class TestSummarize:
    async def test_prepends_importance(self):
        client = make_client("- 要約ポイント1\n- 要約ポイント2", decision=HIGH)

        result = await summarize(client, "Test Title", "Test content body")

        assert result == "重要度: 4/5 ★★★★☆\n\n- 要約ポイント1\n- 要約ポイント2"

    async def test_low_importance_uses_single_sentence(self):
        client = make_client("一文要約", decision=LOW)

        result = await summarize(client, "Title", "Content")

        assert result == "重要度: 2/5 ★★☆☆☆\n\n一文要約"
        writer_call = _calls(client)[0]
        assert "140文字以内の一文" in _message(writer_call, "system")
        assert "response_format" not in writer_call

    async def test_high_importance_uses_bullet_list(self):
        client = make_client("- 要約", decision=_decision(2.0))

        await summarize(client, "Title", "Content")

        assert "3〜5個の箇条書き" in _message(_calls(client)[0], "system")

    async def test_unjudged_importance_falls_back_without_importance_line(self):
        client = make_client("- 要約", decision={"answers": {"importance": {"type": "refusal"}}})

        result = await summarize(client, "Title", "Content")

        assert result == "- 要約"
        assert "判定できなかった" in _message(_calls(client)[0], "system")

    async def test_strips_whitespace(self):
        client = make_client("  - 要約  ", decision=LOW)

        result = await summarize(client, "Title", "Content")

        assert result == "重要度: 2/5 ★★☆☆☆\n\n- 要約"

    @pytest.mark.parametrize("text", [None, "   "])
    async def test_empty_summary_stays_empty(self, text):
        # Raindrop は空の要約を失敗として扱うため、重要度だけの結果にしない
        client = make_client(text, decision=LOW)

        assert await summarize(client, "Title", "Content") == ""

    async def test_uses_reader_model_env(self, monkeypatch):
        monkeypatch.setenv("READER_MODEL", "anthropic/claude-test")
        client = make_client("要約", decision=LOW)

        await summarize(client, "Title", "Content")

        assert all(call["model"] == "anthropic/claude-test" for call in _calls(client))

    async def test_sends_title_and_content_to_llm(self):
        client = make_client("- 要約", decision=LOW)

        await summarize(client, "My Title", "My content body")

        calls = _calls(client)
        assert len(calls) == 1
        assert "My Title" in _message(calls[0], "user")
        assert "My content body" in _message(calls[0], "user")
        assert client.post.await_args.kwargs["body"]["state"] == {"title": "My Title", "content": "My content body"}

    async def test_truncates_content_at_8000_chars(self):
        client = make_client("- 要約", decision=LOW)

        await summarize(client, "Title", "x" * 10000)

        text = _message(_calls(client)[0], "user")
        assert "x" * 8000 in text
        assert "x" * 8001 not in text

    async def test_excerpt_uses_excerpt_prompt(self):
        client = make_client("- 抜粋要約", decision=HIGH)

        await summarize(client, "Title", "Excerpt", importance="high", content_kind="excerpt")

        assert "抜粋要約アシスタント" in _message(_calls(client)[0], "system")

    async def test_omits_trace_name_without_langfuse(self, monkeypatch):
        monkeypatch.setattr(summarizer_module, "_use_langfuse", False)
        client = make_client("要約", decision=LOW)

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


class TestSummarizeWithFeedImportance:
    """フィード単位の importance 設定は要約形式だけを固定し、記事の重要度は判定し続ける。"""

    async def test_low_feed_forces_single_sentence_but_keeps_importance(self):
        client = make_client("短い一文要約", decision=HIGH)

        result = await summarize(client, "Title", "Content", importance="low")

        assert result == "重要度: 4/5 ★★★★☆\n\n短い一文要約"
        client.post.assert_awaited_once()
        assert "140文字以内の一文" in _message(_calls(client)[0], "system")

    async def test_high_feed_forces_bullet_list_but_keeps_importance(self):
        client = make_client("- 詳細1\n- 詳細2", decision=LOW)

        result = await summarize(client, "Title", "Content", importance="high")

        assert result == "重要度: 2/5 ★★☆☆☆\n\n- 詳細1\n- 詳細2"
        client.post.assert_awaited_once()
        assert "3〜5個の箇条書き" in _message(_calls(client)[0], "system")

    async def test_normal_feed_uses_article_importance(self):
        client = make_client("一文要約", decision=LOW)

        await summarize(client, "Title", "Content", importance="normal")

        client.post.assert_awaited_once()
        assert "140文字以内の一文" in _message(_calls(client)[0], "system")


class TestDescribeSummaryError:
    def test_includes_status_code(self):
        exc = RuntimeError("secret input")
        exc.status_code = 429

        assert describe_summary_error(exc) == "RuntimeError 429"
