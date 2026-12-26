import os
from pathlib import Path

from common.config import (
    get_ai_generated_dir,
    get_obsidian_root,
    get_slack_webhook_url,
    get_timezone,
    safe_getenv,
)

__all__ = [
    "DEFAULT_MODEL",
    "DEFAULT_DECISION_MODEL",
    "OPENROUTER_BASE_URL",
    "get_reader_model",
    "get_decision_model",
    "get_openrouter_api_key",
    "get_slack_webhook_url",
    "get_timezone",
    "safe_getenv",
    "SCRIPT_DIR",
    "CACHE_DIR",
    "MAX_ARTICLES",
    "MAX_ARTICLES_NEW",
    "get_obsidian_agent_dir",
    "get_feed_out_dir",
    "get_raindrop_access_token",
]

SCRIPT_DIR = Path(__file__).parent
CACHE_DIR = SCRIPT_DIR / ".cache"

# OpenRouter のモデル slug。READER_MODEL 環境変数で上書きできる
DEFAULT_MODEL = "anthropic/claude-haiku-5.5"
# 要約形式の判定に使う OpenRouter Decisions API のモデル slug。READER_DECISION_MODEL 環境変数で上書きできる
DEFAULT_DECISION_MODEL = "google/gemini-decision-2"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
MAX_ARTICLES = 5  # フィードごとに要約する最大記事数
MAX_ARTICLES_NEW = 1  # last_fetched 未設定（新規追加）フィードに適用する最大記事数


def get_reader_model() -> str:
    """要約に使う OpenRouter のモデル slug を返す。未設定・空なら DEFAULT_MODEL。"""
    return os.getenv("READER_MODEL", "").strip() or DEFAULT_MODEL


def get_decision_model() -> str:
    """要約形式の判定に使う Decisions モデルの slug を返す。未設定・空なら DEFAULT_DECISION_MODEL。"""
    return os.getenv("READER_DECISION_MODEL", "").strip() or DEFAULT_DECISION_MODEL


def get_openrouter_api_key() -> str:
    key = safe_getenv("OPENROUTER_API_KEY").strip()
    if not key:
        raise ValueError("OPENROUTER_API_KEYが空です")
    return key


def get_obsidian_agent_dir() -> Path:
    relative_path = Path(safe_getenv("OBSIDIAN_AGENT_DIR"))
    if relative_path.is_absolute():
        raise ValueError("OBSIDIAN_AGENT_DIRにはOBSIDIAN_ROOTからの相対パスを指定してください")
    path = get_obsidian_root() / relative_path
    if path.is_file():
        raise ValueError("OBSIDIAN_AGENT_DIRにはディレクトリを指定してください")
    return path


def get_feed_out_dir() -> Path:
    return get_ai_generated_dir("feed")


def get_raindrop_access_token() -> str:
    token = safe_getenv('RAINDROP_ACCESS_TOKEN').strip()
    if not token or '\r' in token or '\n' in token:
        raise ValueError('RAINDROP_ACCESS_TOKENが未設定または不正です')
    return token
