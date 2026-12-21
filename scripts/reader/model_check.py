"""要約に使うモデルが OpenRouter で使えるかを確認する。

OpenRouter のモデル一覧 API は APIキーなしで呼べる。
- READER_MODEL（要約の本文生成）は、通常のモデル一覧に存在するかを確認する
- READER_DECISION_MODEL（要約形式の判定）は Decisions API で呼ぶため、
  Decisions モデルの一覧（output_modalities=decisions）に存在するかを確認する
"""
import json
import os
import urllib.parse
import urllib.request
from dataclasses import dataclass

from reader.config import OPENROUTER_BASE_URL, get_decision_model, get_reader_model

MODELS_URL = f"{OPENROUTER_BASE_URL}/models"
TIMEOUT_SECONDS = 30
DECISIONS_MODALITY = "decisions"


@dataclass(frozen=True)
class ModelCheckResult:
    model: str
    ok: bool | None  # None は確認できなかったことを表す
    message: str


def fetch_openrouter_models(output_modalities: str | None = None) -> dict[str, dict]:
    """OpenRouter のモデル一覧を取得し、モデル ID をキーにした辞書で返す。"""
    url = MODELS_URL
    if output_modalities:
        url += "?" + urllib.parse.urlencode({"output_modalities": output_modalities})
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        data = json.load(response)
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ValueError("OpenRouter のモデル一覧の形式が不正です")
    return {
        entry["id"]: entry
        for entry in data["data"]
        if isinstance(entry, dict) and isinstance(entry.get("id"), str)
    }


def _find_model(model: str, models: dict[str, dict]) -> tuple[dict | None, str]:
    """モデルを一覧から探す。`:nitro` などのバリアント指定は基本のモデルで探す。"""
    entry = models.get(model)
    if entry is None and ":" in model:
        base, variant = model.split(":", 1)
        return models.get(base), f"、「:{variant}」は {base} として確認"
    return entry, ""


def evaluate_model(model: str, models: dict[str, dict]) -> ModelCheckResult:
    """モデル一覧と照らし合わせて、要約の本文生成に使えるモデルかを判定する。"""
    entry, variant_note = _find_model(model, models)
    if entry is None:
        return ModelCheckResult(model, False, "NG：OpenRouter に存在しないモデルです")
    return ModelCheckResult(model, True, f"OK：OpenRouter に存在{variant_note}")


def evaluate_decision_model(model: str, decision_models: dict[str, dict]) -> ModelCheckResult:
    """Decisions モデルの一覧と照らし合わせて、要約形式の判定に使えるモデルかを判定する。"""
    entry, variant_note = _find_model(model, decision_models)
    if entry is None:
        return ModelCheckResult(model, False, "NG：OpenRouter の Decisions モデルにありません")
    return ModelCheckResult(model, True, f"OK：Decisions モデルとして存在{variant_note}")


def _check(model: str, output_modalities: str | None, evaluate) -> ModelCheckResult:
    try:
        models = fetch_openrouter_models(output_modalities)
    except Exception as exc:
        # 通信エラー等で確認できなくても、設定の表示は続ける
        return ModelCheckResult(model, None, f"確認できませんでした（{type(exc).__name__}）")
    return evaluate(model, models)


def check_reader_model() -> ModelCheckResult:
    """READER_MODEL を確認する。一覧を取得できない場合は ok=None で返し、例外は投げない。"""
    return _check(get_reader_model(), None, evaluate_model)


def check_decision_model() -> ModelCheckResult:
    """READER_DECISION_MODEL を確認する。一覧を取得できない場合は ok=None で返し、例外は投げない。"""
    return _check(get_decision_model(), DECISIONS_MODALITY, evaluate_decision_model)


def _describe_source(env_name: str) -> str:
    if os.getenv(env_name, "").strip():
        return env_name
    return f"{env_name} 未設定のため既定値"


def describe_model_source() -> str:
    """要約モデル名がどこから来たかを表示用に返す。"""
    return _describe_source("READER_MODEL")


def describe_decision_model_source() -> str:
    """判定モデル名がどこから来たかを表示用に返す。"""
    return _describe_source("READER_DECISION_MODEL")
