import os
import json
from typing import Any, Literal

from reader.config import OPENROUTER_BASE_URL, get_openrouter_api_key, get_reader_model
from reader.feed import IMPORTANCE_HIGH, IMPORTANCE_LOW, normalize_importance


def _is_langfuse_enabled() -> bool:
    value = os.getenv("LANGFUSE_TRACING_ENABLED", "true").strip().lower()
    return value in {"1", "true", "yes", "on"}


def _noop_observe(*args, **kwargs):
    def decorator(func):
        return func

    return decorator


observe = _noop_observe
_use_langfuse = False

if _is_langfuse_enabled():
    try:
        from langfuse import observe as _langfuse_observe
        from langfuse.openai import AsyncOpenAI

        observe = _langfuse_observe
        _use_langfuse = True
    except (ModuleNotFoundError, ImportError):
        # Langfuse が利用できない場合でも要約処理自体は継続する
        from openai import AsyncOpenAI
else:
    from openai import AsyncOpenAI

SummaryFormat = Literal["single_sentence", "bullet_list"]
ContentKind = Literal["body", "excerpt"]

# 重要度から要約形式を強制するマッピング。
# high は常に詳細（箇条書き）、low は詳細を避け一文で簡潔に要約する。
# ここに無い重要度（normal 等）は記事内容から自動判定する。
_IMPORTANCE_FORCED_FORMAT: dict[str, SummaryFormat] = {
    IMPORTANCE_HIGH: "bullet_list",
    IMPORTANCE_LOW: "single_sentence",
}

MAX_CONTENT_CHARS = 8000

SELECTOR_INSTRUCTION = (
    "あなたは記事要約形式の判定アシスタントです。"
    "与えられた記事を読み、一文形式か箇条書き形式のどちらで要約すべきかだけを判断してください。\n"
    "\n"
    "【single_sentence】を選ぶ条件:\n"
    "・人事発表、イベント告知、価格改定など、分析や解説を含まない簡単な事実報道\n"
    "・要点がほぼ1つで、短いニュースとして伝えれば十分な記事\n"
    "\n"
    "【bullet_list】を選ぶ条件:\n"
    "・新しいコンセプト、技術、知見を解説する記事\n"
    "・重要なソフトウェアリリースや製品発表で、新機能や背景説明がある記事\n"
    "・分析、考察、比較、意見を含む記事\n"
    "・論点や要点が複数ある記事\n"
    "\n"
    "`single_sentence` または `bullet_list` のどちらか一方を出力してください。"
)

# 形式判定の構造化出力スキーマ（OpenAI 互換の json_schema 形式）
SUMMARY_FORMAT_RESPONSE_FORMAT: dict[str, Any] = {
    "type": "json_schema",
    "json_schema": {
        "name": "summary_format_selection",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "summary_format": {
                    "type": "string",
                    "enum": ["single_sentence", "bullet_list"],
                    "description": "要約形式。single_sentence か bullet_list のどちらか。",
                }
            },
            "required": ["summary_format"],
            "additionalProperties": False,
        },
    },
}

# 構造化出力（response_format）に対応するプロバイダーにだけルーティングさせる
_REQUIRE_PARAMETERS_BODY: dict[str, Any] = {"provider": {"require_parameters": True}}


def create_client() -> AsyncOpenAI:
    """OpenRouter に接続する非同期クライアントを作る。Langfuse 有効時はトレース付き。"""
    return AsyncOpenAI(base_url=OPENROUTER_BASE_URL, api_key=get_openrouter_api_key())


def forced_summary_format(importance: object) -> SummaryFormat | None:
    """重要度に応じて強制する要約形式を返す。自動判定する場合は None。"""
    return _IMPORTANCE_FORCED_FORMAT.get(normalize_importance(importance))


def _normalize_summary_format(value: object) -> SummaryFormat | None:
    if isinstance(value, dict):
        return _normalize_summary_format(value.get("summary_format"))

    if not isinstance(value, str):
        return None

    normalized = value.strip()
    if normalized.startswith("{"):
        try:
            parsed = json.loads(normalized)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            return _normalize_summary_format(parsed.get("summary_format"))

    normalized = normalized.strip('"').strip("'")
    if normalized == "single_sentence":
        return "single_sentence"
    if normalized == "bullet_list":
        return "bullet_list"
    return None


def _summary_writer_instruction(summary_format: object, content_kind: object = "body") -> str:
    normalized_format = _normalize_summary_format(summary_format)
    common_instruction = (
        "あなたは記事要約アシスタントです。"
        "すべての内容は日本語で出力してください。"
        "5W1Hをできるだけ明確にしてください。"
        "誤『新機能をリリース』→正『x月x日、GitHubが新機能をリリース』"
    )

    if content_kind == "excerpt":
        common_instruction = (
            "あなたは抜粋要約アシスタントです。日本語で出力してください。"
            "与えられた抜粋の範囲だけを要約し、情報を補わないでください。"
            "5W1Hなど抜粋にない情報を推測せず、記事全体を読んだように書かないでください。"
        )

    if normalized_format == "single_sentence":
        return (
            common_instruction
            + "事実のみを伝える簡単なニュース記事として扱い、140文字以内の一文で要約してください。"
            + "一文のみを出力し、前置きや補足は不要です。"
        )

    if normalized_format == "bullet_list":
        return (
            common_instruction
            + "解説・分析・複数論点を含む記事として扱い、3〜5個の箇条書きで要約してください。"
            + "各項目は『- 』で始め、簡潔に1〜2文でまとめてください。"
            + "箇条書きのみを出力し、それ以外の前置きや説明は不要です。"
        )

    return (
        common_instruction
        + "要約形式が判定できなかったため、安全側で3〜5個の箇条書きで要約してください。"
        + "各項目は『- 』で始め、簡潔に1〜2文でまとめてください。"
        + "箇条書きのみを出力し、それ以外の前置きや説明は不要です。"
    )


def build_user_message(title: str, content: str) -> str:
    return (
        f"以下の記事を日本語で要約してください。\n\n"
        f"タイトル: {title}\n\n"
        f"内容:\n{content[:MAX_CONTENT_CHARS]}"
    )


def _trace_kwargs(name: str) -> dict[str, Any]:
    # langfuse.openai のラッパーは name で generation 名を付けられる。素の openai には渡せない。
    return {"name": name} if _use_langfuse else {}


async def _complete(client: AsyncOpenAI, *, system: str, user: str, name: str, **kwargs: Any) -> str:
    response = await client.chat.completions.create(
        model=get_reader_model(),
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        **_trace_kwargs(name),
        **kwargs,
    )
    if not response.choices:
        return ""
    return response.choices[0].message.content or ""


async def select_summary_format(client: AsyncOpenAI, message: str) -> SummaryFormat | None:
    """記事が一文要約向きか箇条書き要約向きかを LLM で判定する。判定不能なら None。"""
    text = await _complete(
        client,
        system=SELECTOR_INSTRUCTION,
        user=message,
        name="summary_format_selector",
        response_format=SUMMARY_FORMAT_RESPONSE_FORMAT,
        extra_body=_REQUIRE_PARAMETERS_BODY,
    )
    return _normalize_summary_format(text)


@observe(name="summarize", capture_input=False, capture_output=False)
async def summarize(
    client: AsyncOpenAI,
    title: str,
    content: str,
    *,
    importance: str = "normal",
    content_kind: ContentKind = "body",
) -> str:
    message = build_user_message(title, content)
    # 重要度で要約形式が強制される場合は、判定LLMを呼ばない
    summary_format = forced_summary_format(importance)
    if summary_format is None:
        summary_format = await select_summary_format(client, message)
    result = await _complete(
        client,
        system=_summary_writer_instruction(summary_format, content_kind),
        user=message,
        name="summary_writer",
    )
    return result.strip()


def describe_summary_error(exc: Exception) -> str:
    """要約失敗の通知用に、入力を含まない短い説明（例外型とAPIのコード・ステータス）を返す。"""
    parts = [type(exc).__name__]
    for attr in ("status_code", "code", "status"):
        value = getattr(exc, attr, None)
        if value is not None:
            parts.append(str(value))
    # openai の例外は status_code と code が同じ値になることが多いので重複を除く
    return " ".join(dict.fromkeys(parts))
