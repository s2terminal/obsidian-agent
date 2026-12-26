# Reader & Summarizer

RSS / Markdown / Raindrop から最新記事を取得し、OpenRouter 経由の LLM で日本語要約を生成するスクリプト。

## 実行方法

ホストでmiseを使う場合:

```bash
mise run run_reader
mise run feed_check
mise run feed_check -- --fetch
mise run feed_check -- --summarize
mise run feed_check -- --summarize --limit 1
```

Podman Composeを使う場合:

```bash
podman compose run --rm app python main.py reader
podman compose run --rm app python main.py reader check --fetch
podman compose run --rm app python main.py reader check --summarize
```

### 前提条件

- mise、またはPodmanとPodman Compose
- `.env`に `OPENROUTER_API_KEY` とホスト側の必要なパスを設定
- 要約文の生成に使うモデルは `READER_MODEL` で変更できる（OpenRouter のモデル slug）
- 記事の重要度の判定には、OpenRouter の Decisions API（`POST /api/v1/decisions`）を使う。判定に使うモデルは `READER_DECISION_MODEL` で変更できる。指定できるのは Decisions 用のモデルだけで、通常のチャットモデルは指定できない
- `READER_MODEL` や `READER_DECISION_MODEL` を変えたら `mise run feed_check` で確認する。`READER_MODEL` は OpenRouter に存在するかを、`READER_DECISION_MODEL` は Decisions 用のモデル一覧に存在するかを表示する

## ファイル構成

- `scripts/reader/main.py`: フィード取得と要約の実行処理。
- `scripts/reader/.cache/`: 要約失敗記事のキャッシュ（gitignore済み）。
- `ai-generated/feed/{yyyy}/{mm-dd}.md`: 実行日ごとの要約出力。

## フィード設定と実行状態

環境変数 `OBSIDIAN_AGENT_DIR` は、`OBSIDIAN_ROOT` からの相対パスでディレクトリを指定します。

```dotenv
OBSIDIAN_ROOT=/path/to/obsidian/Vault
OBSIDIAN_AGENT_DIR=obsidian_agent
```

### feed.md（人間が編集する設定）

この例では `/path/to/obsidian/Vault/obsidian_agent/feed.md` にMarkdownとして保存し、最初の `yaml` コードブロックから設定を読み込みます。

````markdown
# 購読フィード

```yaml
feeds:
- url: https://example.com/feed.xml
  title: 表示用のフィード名
  active: true
- url: https://example.com/rss
  max_articles: 10
  importance: low
- url: https://example.com/release-notes.md
  web_url: https://example.com/release-notes
  title: リリースノート
```
````

- `url`: フィードまたは Raindrop コレクションの URL。必須、ファイル内で一意
- `web_url`: 任意の閲覧用URL。指定する場合は空でない文字列。フィード見出しのリンク先に使い、Markdownでは記事見出しにも使います。RSS / Raindropの記事リンクは各記事のURLを使います。省略時は従来のリンク先を使います。
- `title`: 任意の表示名。RSS本体のタイトルより優先します。
- `active`: `false` のフィードは処理しません。
- `max_articles`: 最大要約件数。省略時は通常5件、取得時刻のない新規フィードは1件。
- `importance`: 要約の詳しさ（フィード単位）。省略時は `normal` 。記事ごとに判定する重要度（1〜5）とは別の設定。
- `type`: `markdown` を指定するとMarkdown形式として取得。URL末尾が `.md` または `.md.txt` の場合も自動判定。

取得先、記事ID、キャッシュ、`status.yaml` の識別には引き続き `url` を使います。
`web_url` の変更は次回生成する出力（要約の再試行を含む）に反映され、既存の出力ファイルは書き換えません。

### 記事の重要度と要約形式

記事ごとに、判定モデル（`READER_DECISION_MODEL`）で重要度を判定し、重要度に応じて一文要約か箇条書き要約かを決める。
判定した重要度は要約の先頭に出力する。

### importance（フィード単位の設定）による要約の出し分け

フィードごとに `importance` を設定すると、記事の重要度に関係なく要約形式を固定できる。

| 値 | 挙動 |
|---|---|
| `high` | 常に詳細な箇条書き（3〜5個）で要約する |
| `normal` | 記事の重要度から一文要約か箇条書き要約かを決める（デフォルト） |
| `low` | 詳細な要約はせず、常に140文字以内の一文で簡潔に要約する |

`high` と `low` のフィードでも、記事の重要度は判定して要約の先頭に出力する。

## チェックモード（reader check）

確認用のコマンド。いずれもファイル・状態・Slack通知などの副作用はない。

| コマンド | 動作 |
|---|---|
| `reader check` | モデルの確認結果と、設定・取得位置・未処理件数を表示（フィードの取得なし） |
| `reader check --fetch` | 実際にフィードを取得して、取得件数・新着件数・要約対象の目安を表示 |
| `reader check --summarize` | 取得した記事の要約まで行い標準出力へ流す |
| `reader check --summarize --limit N` | 要約を全フィード合計で `N` 件までに絞る |

## 処理フロー

1. `feed.md` の設定と `status.yaml` の取得時刻を読み、フィードを取得
2. キャッシュと照合し、未処理の記事を特定
3. OpenRouter 経由の LLM で要約形式（一文か箇条書きか）を判定し、日本語で要約
4. `ai-generated/feed/yyyy/mm-dd.md` に結果を書き出し
5. RSS / Markdown は書き出し成功後に `last_fetched` を更新。Raindrop は取得位置と記事を要約前に保存し、出力後に完了状態を保存

## キャッシュの仕組み

`.cache/` ディレクトリに、フィードURLのSHA-256ハッシュをファイル名としたJSONを保存する。

RSS / Markdown のキャッシュは要約失敗記事だけを保存する。
Raindrop は `status.yaml` の `raindrop` に、URL ごとの取得位置（`last_fetched` / `boundary_ids`）と
記事（`items`）を保存する。

## Raindrop の設定

個人用 Test token を `.env` の `RAINDROP_ACCESS_TOKEN` に設定し、既存の `feed.md` に URL を追加する。
トークンは [Raindrop のアプリ設定](https://app.raindrop.io/settings/integrations)で発行する。
`type` は URL から自動判定するため不要。

```yaml
feeds:
  - 後で読む:
    active: true
    url: https://app.raindrop.io/my/12345678
    title: Raindrop の後で読む
    importance: normal
```

- URL の ID は自分のコレクションに置き換える。全体は `/my/0`、未分類は `/my/-1`。

## 出力フォーマット

```markdown
## [フィード](フィードURL)

### 2026/03/20

#### [記事タイトル](https://example.com/article)

- 要約1
- 要約2
- 要約3

#### [別の記事](https://example.com/another)

- 要約1
- 要約2
```

- ファイル名 (`mm-dd.md`): スクリプト実行日
- 見出し (`## [フィード](フィードURL)`): フィード単位にまとめる。並びは feed yaml の記載順
- 見出し (`### YYYY/MM/DD`): 記事の投稿日。フィード内で新しい順に並ぶ
- 同じ実行日に複数回実行した場合、同一ファイルに追記される
