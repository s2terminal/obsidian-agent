"""実際に LLM を呼び出して要約の品質を評価するテスト。

`-m llm_eval` を付けたときだけ実行される。OPENROUTER_API_KEY が必要。
期待する要約との ROUGE-1 F 値が test_config.json の閾値以上であれば合格とする。
"""

import json
import re
from pathlib import Path

import pytest
from rouge_score import rouge_scorer

from reader.summarizer import create_client, summarize

EVAL_DIR = Path(__file__).parent
EVAL_FILE = EVAL_DIR / "summarizer_eval.test.json"
CONFIG_FILE = EVAL_DIR / "test_config.json"

_PROMPT_PATTERN = re.compile(r"タイトル: (?P<title>.*?)\n\n内容:\n(?P<content>.*)", re.DOTALL)
# 要約の先頭に付く重要度の行。期待する要約には含まれないため、採点の前に取り除く
_IMPORTANCE_LINE_PATTERN = re.compile(r"\A重要度: \d/\d [★☆]+\n\n")


class CharTokenizer:
    """日本語を評価するため、空白以外の1文字を1トークンとして扱う。

    rouge-score の標準 tokenizer は英数字以外を捨てるため、日本語の文章を正しく採点できない。
    """

    def tokenize(self, text: str) -> list[str]:
        return [ch for ch in text if not ch.isspace()]


def _text(content: dict) -> str:
    return "".join(part.get("text", "") for part in content["parts"])


def _load_cases() -> list[pytest.param]:
    eval_set = json.loads(EVAL_FILE.read_text(encoding="utf-8"))
    cases = []
    for case in eval_set["eval_cases"]:
        turn = case["conversation"][0]
        match = _PROMPT_PATTERN.search(_text(turn["user_content"]))
        assert match is not None, f"{case['eval_id']}: タイトルと内容を読み取れません"
        cases.append(pytest.param(
            match["title"], match["content"], _text(turn["final_response"]), id=case["eval_id"],
        ))
    return cases


def _threshold() -> float:
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))["criteria"]["response_match_score"]


@pytest.mark.llm_eval
@pytest.mark.parametrize(("title", "content", "expected"), _load_cases())
async def test_summarizer_eval(title: str, content: str, expected: str):
    actual = await summarize(create_client(), title, content)
    summary = _IMPORTANCE_LINE_PATTERN.sub("", actual)

    scorer = rouge_scorer.RougeScorer(["rouge1"], tokenizer=CharTokenizer())
    score = scorer.score(expected, summary)["rouge1"].fmeasure
    print(f"\nROUGE-1 F: {score:.3f}\n要約:\n{actual}")
    assert score >= _threshold()
