"""READER_MODEL が OpenRouter で使えるモデルかを確認する。

OpenRouter のモデル一覧 API は APIキーなしで呼べる。
要約の形式判定は構造化出力（require_parameters 付き）を使うため、
モデルが存在するだけでなく、構造化出力に対応していることも確認する。
"""
import json
import os
import urllib.request
from dataclasses import dataclass

from reader.config import OPENROUTER_BASE_URL, get_reader_model

MODELS_URL = f"{OPENROUTER_BASE_URL}/models"
TIMEOUT_SECONDS = 30
STRUCTURED_OUTPUTS_PARAM = "structured_outputs"


@dataclass(frozen=True)
class ModelCheckResult:
    model: str
    ok: bool | None  # None は確認できなかったことを表す
    message: str


def fetch_openrouter_models() -> dict[str, dict]:
    """OpenRouter のモデル一覧を取得し、モデル ID をキーにした辞書で返す。"""
    request = urllib.request.Request(MODELS_URL, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        data = json.load(response)
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ValueError("OpenRouter のモデル一覧の形式が不正です")
    return {
        entry["id"]: entry
        for entry in data["data"]
        if isinstance(entry, dict) and isinstance(entry.get("id"), str)
    }


def evaluate_model(model: str, models: dict[str, dict]) -> ModelCheckResult:
    """モデル一覧と照らし合わせて、要約に使えるモデルかを判定する。"""
    entry = models.get(model)
    variant_note = ""
    if entry is None and ":" in model:
        # `:nitro` などのバリアント指定は一覧に載らないことがあるので、基本のモデルで確認する
        base, variant = model.split(":", 1)
        entry = models.get(base)
        variant_note = f"、「:{variant}」は {base} として確認"
    if entry is None:
        return ModelCheckResult(model, False, "NG：OpenRouter に存在しないモデルです")

    supported = entry.get("supported_parameters") or []
    if STRUCTURED_OUTPUTS_PARAM not in supported:
        return ModelCheckResult(
            model, False, f"NG：構造化出力に対応していないため、要約に使えません{variant_note}"
        )
    return ModelCheckResult(model, True, f"OK：構造化出力に対応{variant_note}")


def check_reader_model() -> ModelCheckResult:
    """READER_MODEL を確認する。一覧を取得できない場合は ok=None で返し、例外は投げない。"""
    model = get_reader_model()
    try:
        models = fetch_openrouter_models()
    except Exception as exc:
        # 通信エラー等で確認できなくても、設定の表示は続ける
        return ModelCheckResult(model, None, f"確認できませんでした（{type(exc).__name__}）")
    return evaluate_model(model, models)


def describe_model_source() -> str:
    """モデル名がどこから来たかを表示用に返す。"""
    if os.getenv("READER_MODEL", "").strip():
        return "READER_MODEL"
    return "READER_MODEL 未設定のため既定値"
