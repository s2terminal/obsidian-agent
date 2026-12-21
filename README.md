# Obsidian Agent

Obsidianのノートに対してAIエージェントで操作を行うツール群です。

.envを設定して、`mise run`で実行。

`OBSIDIAN_AGENT_DIR` には `feed.md` を置くディレクトリを `OBSIDIAN_ROOT` からの相対パスで指定。
設定は `obsidian_agent/feed.md`。

## ホストでmiseを使う

miseをインストールしたホストでは、コンテナを使わずに実行できます。
初回はmiseでPython（3.14系）、Node.js、npm、uvをインストールします。

```bash
mise install
```

RSS / Markdown / Raindrop の Reader を実行します。

```bash
mise run run_reader
mise run feed_check
mise run feed_check -- --fetch
mise run feed_check -- --summarize
mise run feed_check -- --summarize --limit 1
```

`feed_check` は設定のみを表示します。最初に、要約文の生成に使うモデル（`READER_MODEL`）が
OpenRouter に存在するかと、記事の重要度の判定に使うモデル（`READER_DECISION_MODEL`）が
OpenRouter の Decisions 用モデルの一覧に存在するかも確認して表示します。
`--fetch` を付けると実際にフィードを取得して
件数を確認し、`--summarize` では要約まで行って標準出力に流します。
`--summarize` に `--limit N` を付けると、全フィードを通して要約を `N` 件で止めます。
いずれもファイルや取得位置は更新しません。

## Podman Composeを使う

PodmanとPodman Composeをインストールし、開発用イメージをビルドします。

```bash
podman compose build
```

`compose.yaml`は開発用の`development`ステージを使用します。
開発用依存関係を含み、リポジトリを`/app`へマウントするため、
Pythonコードの変更はイメージの再ビルドなしで反映されます。
`pyproject.toml`または`uv.lock`を変更した場合は、イメージを再ビルドしてください。

開発用コンテナには固定の`ENTRYPOINT`を設定していません。
任意のコマンドを指定できるため、bashも直接起動できます。

```bash
podman compose run --rm app bash
```

### Podman Composeでアプリを実行する

RSS / Markdown / Raindrop の Reader を実行します。

```bash
podman compose run --rm app python main.py reader
```

設定したフィードの確認と、ファイルを更新しない取得・要約の確認には、
以下のコマンドを使用します。

```bash
podman compose run --rm app python main.py reader check
podman compose run --rm app python main.py reader check --fetch
podman compose run --rm app python main.py reader check --summarize
```

RSSリーダーのキャッシュは、Podmanの名前付きボリューム
`obsidian-agent_reader-cache`に保存されます。

### Podman Composeでテストする

開発用イメージにはpytestなどの開発用依存関係が含まれます。

```bash
podman compose run --rm app pytest tests/
```

## 実行用イメージをビルドする

`Containerfile`の最終ステージは、開発用依存関係を含まない`runtime`です。
Composeを使用しないイメージビルドでは、`runtime`ステージが使用されます。

```bash
podman build -t obsidian-agent .
```

## 開発者向け

以下のコマンドでテストを実行。

```bash
mise run test
```

LLMを実際に呼び出す評価テスト（`llm_eval` マーカー）は通常のテスト実行では除外されます。
明示的に実行するには以下のコマンドを使用してください。

```bash
mise run test -- -m llm_eval -s
```

評価テストは `OPENROUTER_API_KEY` を使って実際に要約を生成します。
`tests/reader/summarizer_eval.test.json` の期待する要約と文字単位のROUGE-1で比べ、
F値が `tests/reader/test_config.json` の `response_match_score` 以上なら合格です。
`READER_MODEL` や `READER_DECISION_MODEL` を変えて実行すると、モデルごとの要約を比べられます。

重要度の回帰テスト（`tests/reader/test_importance_eval.py`）も `llm_eval` マーカーで実行されます。
`tests/reader/importance_eval.test.json` の各記事について、判定した重要度が `expected_importance` と一致すれば合格です。
重要度の基準を変えたときは、このテストで既存の記事の判定が崩れていないかを確かめてください。

## Raindrop の後で読む

`.env` に `RAINDROP_ACCESS_TOKEN` を設定し、`feed.md` にコレクション URL を追加します。
初回は最新1件、以降は保存日時に基づいて新着を取り込みます。API は GET のみで、Raindrop のデータは変更しません。
設定例と状態管理は [Reader の README](scripts/reader/README.md#raindrop-の設定) を参照してください。
