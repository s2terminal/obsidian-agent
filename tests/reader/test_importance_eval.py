"""実際に判定モデルを呼び出して、記事の重要度の判定結果を確かめる回帰テスト。

`-m llm_eval` を付けたときだけ実行される。OPENROUTER_API_KEY が必要。
importance_eval.test.json の各記事について、判定した重要度が expected_importance と一致すれば合格とする。
重要度の基準（summarizer.py の IMPORTANCE_QUESTION）を変えたら、このテストで既存の判定が崩れていないかを確かめる。
"""

import json
from pathlib import Path

import pytest

from reader.summarizer import create_client, judge_importance

EVAL_FILE = Path(__file__).parent / "importance_eval.test.json"


def _load_cases() -> list[pytest.param]:
    eval_set = json.loads(EVAL_FILE.read_text(encoding="utf-8"))
    return [
        pytest.param(case["title"], case["content"], case["expected_importance"], id=case["id"])
        for case in eval_set["eval_cases"]
    ]


@pytest.mark.llm_eval
@pytest.mark.parametrize(("title", "content", "expected"), _load_cases())
async def test_importance_eval(title: str, content: str, expected: int):
    actual = await judge_importance(create_client(), title, content)

    print(f"\n重要度: {actual}（期待 {expected}） {title}")
    assert actual == expected
