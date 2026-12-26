import io
import json
from unittest.mock import MagicMock

import pytest

from reader import model_check
from reader.checker import check
from reader.config import DEFAULT_DECISION_MODEL, DEFAULT_MODEL
from reader.model_check import (
    check_decision_model,
    check_reader_model,
    describe_decision_model_source,
    describe_model_source,
    evaluate_decision_model,
    evaluate_model,
)

MODELS = {
    "google/gemini-3.8-flash": {"id": "google/gemini-3.8-flash"},
    "google/gemini-omni-1.2-flash": {"id": "google/gemini-omni-1.2-flash"},
}
DECISION_MODELS = {
    "google/gemini-decision-2": {"id": "google/gemini-decision-2"},
}


class TestEvaluateModel:
    def test_ok_when_model_exists(self):
        result = evaluate_model("google/gemini-3.8-flash", MODELS)

        assert result.ok is True
        assert result.message == "OK：OpenRouter に存在"

    def test_ng_when_model_does_not_exist(self):
        result = evaluate_model("gemini-3.8-flash", MODELS)

        assert result.ok is False
        assert "存在しない" in result.message

    def test_variant_is_checked_with_base_model(self):
        result = evaluate_model("google/gemini-3.8-flash:nitro", MODELS)

        assert result.ok is True
        assert "「:nitro」は google/gemini-3.8-flash として確認" in result.message

    def test_unknown_base_of_variant_is_ng(self):
        assert evaluate_model("google/unknown:nitro", MODELS).ok is False


class TestEvaluateDecisionModel:
    def test_ok_when_in_decision_models(self):
        result = evaluate_decision_model("google/gemini-decision-2", DECISION_MODELS)

        assert result.ok is True
        assert result.message == "OK：Decisions モデルとして存在"

    def test_ng_when_not_decision_model(self):
        # 通常のチャットモデルは Decisions API では使えない
        result = evaluate_decision_model("google/gemini-3.8-flash", DECISION_MODELS)

        assert result.ok is False
        assert "Decisions モデルにありません" in result.message


class TestCheckReaderModel:
    def test_uses_reader_model_env(self, monkeypatch):
        monkeypatch.setenv("READER_MODEL", "google/unknown")
        monkeypatch.setattr(model_check, "fetch_openrouter_models", lambda output_modalities=None: MODELS)

        result = check_reader_model()

        assert result.model == "google/unknown"
        assert result.ok is False

    def test_fetch_failure_is_reported_without_raising(self, monkeypatch):
        monkeypatch.delenv("READER_MODEL", raising=False)
        monkeypatch.setattr(model_check, "fetch_openrouter_models", MagicMock(side_effect=TimeoutError()))

        result = check_reader_model()

        assert result.model == DEFAULT_MODEL
        assert result.ok is None
        assert result.message == "確認できませんでした（TimeoutError）"


class TestCheckDecisionModel:
    def test_fetches_decision_models(self, monkeypatch):
        monkeypatch.delenv("READER_DECISION_MODEL", raising=False)
        fetch = MagicMock(return_value={DEFAULT_DECISION_MODEL: {"id": DEFAULT_DECISION_MODEL}})
        monkeypatch.setattr(model_check, "fetch_openrouter_models", fetch)

        result = check_decision_model()

        assert result.model == DEFAULT_DECISION_MODEL
        assert result.ok is True
        fetch.assert_called_once_with("decisions")

    def test_uses_decision_model_env(self, monkeypatch):
        monkeypatch.setenv("READER_DECISION_MODEL", "google/gemini-3.8-flash")
        monkeypatch.setattr(model_check, "fetch_openrouter_models", lambda output_modalities=None: DECISION_MODELS)

        result = check_decision_model()

        assert result.model == "google/gemini-3.8-flash"
        assert result.ok is False

    def test_fetch_failure_is_reported_without_raising(self, monkeypatch):
        monkeypatch.setattr(model_check, "fetch_openrouter_models", MagicMock(side_effect=TimeoutError()))

        assert check_decision_model().ok is None


class TestDescribeModelSource:
    def test_env_set(self, monkeypatch):
        monkeypatch.setenv("READER_MODEL", "anthropic/claude-test")
        assert describe_model_source() == "READER_MODEL"

    @pytest.mark.parametrize("value", [None, "", "  "])
    def test_env_unset_or_blank(self, monkeypatch, value):
        if value is None:
            monkeypatch.delenv("READER_MODEL", raising=False)
        else:
            monkeypatch.setenv("READER_MODEL", value)
        assert describe_model_source() == "READER_MODEL 未設定のため既定値"

    def test_decision_model_source(self, monkeypatch):
        monkeypatch.delenv("READER_DECISION_MODEL", raising=False)
        assert describe_decision_model_source() == "READER_DECISION_MODEL 未設定のため既定値"
        monkeypatch.setenv("READER_DECISION_MODEL", "google/gemini-decision-1")
        assert describe_decision_model_source() == "READER_DECISION_MODEL"


class TestFetchOpenrouterModels:
    def test_parses_model_list(self, monkeypatch):
        body = {"data": [{"id": "a/b", "supported_parameters": []}, {"name": "IDなし"}, "不正"]}
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            return io.BytesIO(json.dumps(body).encode())

        # conftest の差し替えを外し、本物の関数を呼ぶ
        monkeypatch.undo()
        monkeypatch.setattr(model_check.urllib.request, "urlopen", fake_urlopen)

        assert model_check.fetch_openrouter_models() == {"a/b": {"id": "a/b", "supported_parameters": []}}
        assert captured["url"] == "https://openrouter.ai/api/v1/models"

    def test_passes_output_modalities(self, monkeypatch):
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            return io.BytesIO(b'{"data": []}')

        monkeypatch.undo()
        monkeypatch.setattr(model_check.urllib.request, "urlopen", fake_urlopen)

        assert model_check.fetch_openrouter_models("decisions") == {}
        assert captured["url"] == "https://openrouter.ai/api/v1/models?output_modalities=decisions"

    def test_rejects_unexpected_shape(self, monkeypatch):
        # conftest の差し替えを外し、本物の関数を呼ぶ
        monkeypatch.undo()
        monkeypatch.setattr(model_check.urllib.request, "urlopen", lambda request, timeout: io.BytesIO(b"[]"))

        with pytest.raises(ValueError):
            model_check.fetch_openrouter_models()


def test_check_prints_model_before_feeds(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("READER_MODEL", raising=False)
    monkeypatch.delenv("READER_DECISION_MODEL", raising=False)
    monkeypatch.setenv("OBSIDIAN_ROOT", str(tmp_path))
    monkeypatch.setenv("OBSIDIAN_AGENT_DIR", ".")
    tmp_path.joinpath("feed.md").write_text("```yaml\nfeeds: []\n```", encoding="utf-8")

    check()

    output = capsys.readouterr().out
    assert output.startswith(f"モデル: {DEFAULT_MODEL}（READER_MODEL 未設定のため既定値）\n")
    assert "    確認         : OK：OpenRouter に存在\n" in output
    assert f"判定モデル: {DEFAULT_DECISION_MODEL}（READER_DECISION_MODEL 未設定のため既定値）\n" in output
    assert "    確認         : OK：Decisions モデルとして存在\n" in output
    assert output.index("判定モデル") < output.index("フィード数: 0")
