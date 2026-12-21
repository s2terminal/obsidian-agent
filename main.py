import sys
from pathlib import Path
from typing import Annotated

import typer

# scripts/ を import ルートに加え、reader / common / research を
# トップレベルパッケージとして絶対 import できるようにする（pytest の pythonpath と一致）
sys.path.insert(0, str(Path(__file__).parent / "scripts"))

app = typer.Typer(no_args_is_help=True)
reader_app = typer.Typer()
research_app = typer.Typer()


@app.callback()
def cli() -> None:
    """Obsidian Agent CLI。"""


@reader_app.callback(invoke_without_command=True)
def reader(ctx: typer.Context):
    """RSS / Markdown / Raindrop を取得・要約します。"""
    if ctx.invoked_subcommand is not None:
        return
    from reader.main import run as run_reader_main
    run_reader_main()


@reader_app.command("check")
def reader_check(
    fetch: Annotated[
        bool,
        typer.Option(
            "--fetch",
            help="設定に加えて実際にフィードを取得し、取得件数と要約対象の目安を表示します",
        ),
    ] = False,
    summarize: Annotated[
        bool,
        typer.Option(
            "--summarize",
            help="取得した記事の要約まで行い標準出力に流します。last_fetched と要約ファイルは更新しません",
        ),
    ] = False,
    limit: Annotated[
        int | None,
        typer.Option(
            "--limit",
            min=1,
            help="--summarize で要約する記事の合計の上限。全フィードを通して数えます",
        ),
    ] = None,
) -> None:
    """ソース設定と取得位置・未処理件数を表示します。"""
    if limit is not None and not summarize:
        raise typer.BadParameter("--limit は --summarize と一緒に指定してください", param_hint="--limit")
    from reader.checker import check
    check(fetch=fetch, summarize=summarize, limit=limit)


@research_app.callback(invoke_without_command=True)
def research(
    query: Annotated[list[str], typer.Argument(help="リサーチ内容")],
) -> None:
    """Deep Research を実行します。"""
    from research.main import run as run_research
    run_research(" ".join(query))


app.add_typer(reader_app, name="reader")
app.add_typer(research_app, name="research")

if __name__ == "__main__":
    app()
