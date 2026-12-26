from datetime import datetime
from pathlib import Path

from reader.config import get_feed_out_dir, get_timezone
from reader.state import atomic_write


def render_news(new_articles: list[dict]) -> str:
    # 記事をフィード→日付の順にグループ化する。
    # フィードの並びは new_articles の出現順（feed yaml の順）を保つ。
    by_feed: dict[tuple[str, str], dict[str, list[dict]]] = {}
    for article in new_articles:
        feed_key = (article.get("feed_title", ""), article.get("feed_link", ""))
        date_key = article["published"]
        by_feed.setdefault(feed_key, {}).setdefault(date_key, []).append(article)

    lines: list[str] = []
    for (feed_title, feed_link), by_date in by_feed.items():
        lines.append(f"## [{feed_title}]({feed_link})\n")
        for date_str in sorted(by_date.keys(), reverse=True):
            lines.append(f"### {date_str}\n")
            for article in by_date[date_str]:
                lines.append(f"#### [{article['title']}]({article['link']})\n")
                if article.get("summary"):
                    if article.get("content_kind") == "excerpt":
                        lines.append("抜粋の要約:\n")
                    lines.append(f"{article['summary']}\n")

    return "\n".join(lines).rstrip("\n") + "\n" if lines else ""


def write_news(new_articles: list[dict], feed_out_dir: Path | None = None):
    out_dir = feed_out_dir or get_feed_out_dir()
    # ファイル名はスクリプト実行日（設定タイムゾーン準拠）
    today = datetime.now(get_timezone())
    md_path = out_dir / today.strftime("%Y") / today.strftime("%m-%d.md")
    md_path.parent.mkdir(parents=True, exist_ok=True)

    existing = md_path.read_text(encoding="utf-8") if md_path.exists() else ""
    rendered = render_news(new_articles)

    if existing:
        atomic_write(md_path, existing.rstrip("\n") + "\n\n" + rendered)
    else:
        atomic_write(md_path, rendered)

    return md_path
