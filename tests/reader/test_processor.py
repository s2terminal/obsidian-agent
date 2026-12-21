from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from reader.cache import cache_path


class TestProcessFeed:
    """process_feed のテスト。feedparser と summarize をモックして検証する。"""

    @pytest.fixture(autouse=True)
    def setup_cache_dir(self, tmp_path, monkeypatch):
        """キャッシュディレクトリを tmp_path に差し替える。"""
        self.cache_dir = tmp_path / "cache"
        self.cache_dir.mkdir()
        monkeypatch.setattr("reader.cache.CACHE_DIR", self.cache_dir)
        monkeypatch.setattr("reader.main.load_cache", lambda url: self._load_cache(url))
        monkeypatch.setattr("reader.main.save_cache", lambda url, cache: self._save_cache(url, cache))
        self._caches: dict[str, dict] = {}

    def _load_cache(self, url):
        from reader.cache import load_cache
        return load_cache(url, self.cache_dir)

    def _save_cache(self, url, cache):
        from reader.cache import save_cache
        save_cache(url, cache, self.cache_dir)

    @pytest.mark.parametrize("web_url", [None, "https://example.com/releases"])
    @pytest.mark.parametrize("retry", [False, True])
    async def test_markdown_display_links_and_fetch_identity(self, monkeypatch, web_url, retry):
        from reader.main import process_feed
        from reader.sources import markdown
        from reader.writer import render_news

        url = "https://example.com/releases.md"
        entries = markdown.parse_md_feed(url, "## September 06, 2026\n本文")
        fetch = MagicMock(return_value=entries)
        monkeypatch.setattr(markdown, "fetch_md_feed", fetch)
        summarize = AsyncMock(return_value="要約")
        monkeypatch.setattr("reader.main.summarize", summarize)
        if retry:
            self._save_cache(url, {entries[0]["id"]: {
                "title": "再試行", "link": "https://example.com/old.md",
                "content": "再試行本文", "published": "2026/09/06",
            }})
        feed = {"url": url, "title": "更新"}
        if web_url is not None:
            feed["web_url"] = web_url
        articles, errors = await process_feed(MagicMock(), feed)
        assert errors == []
        fetch.assert_called_once_with(url)
        assert len(articles) == 1
        expected_link = web_url or url
        assert articles[0]["feed_link"] == expected_link
        expected_article_link = web_url or ("https://example.com/old.md" if retry else url)
        assert articles[0]["link"] == expected_article_link
        rendered = render_news(articles)
        assert f"### [更新]({expected_link})" in rendered
        assert f"#### [{articles[0]['title']}]({expected_article_link})" in rendered
        assert self._load_cache(url) == {}
        assert cache_path(url, self.cache_dir).exists()
        assert summarize.await_args.args[2] == ("再試行本文" if retry else "本文")

    async def test_rss_web_url_only_overrides_feed_link(self, monkeypatch):
        from reader.main import process_feed

        parse = MagicMock(return_value=self._make_feed_result([self._make_entry()]))
        monkeypatch.setattr("reader.sources.rss.feedparser.parse", parse)
        monkeypatch.setattr("reader.main.summarize", AsyncMock(return_value="要約"))
        articles, errors = await process_feed(MagicMock(), {
            "url": "https://example.com/rss", "web_url": "https://example.com/home",
        })
        assert errors == []
        parse.assert_called_once_with("https://example.com/rss")
        assert articles[0]["feed_link"] == "https://example.com/home"
        assert articles[0]["link"] == "https://example.com/1"

    def _make_entry(self, eid="e1", title="Test Article", link="https://example.com/1",
                    summary="Article content"):
        return {"id": eid, "title": title, "link": link, "summary": summary}

    def _make_feed_result(self, entries, bozo=False, feed_title="Test Feed", feed_link="https://example.com"):
        feed = MagicMock()
        feed.bozo = bozo
        feed.entries = entries
        feed.feed.title = feed_title
        feed.feed.link = feed_link
        return feed

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_new_articles(self, mock_parse, mock_summarize):
        mock_parse.return_value = self._make_feed_result([
            self._make_entry("e1", "Article 1"),
            self._make_entry("e2", "Article 2"),
        ])
        mock_summarize.return_value = "- 要約"

        from reader.main import process_feed
        runner = MagicMock()
        articles, errors = await process_feed(runner, {
            "url": "https://example.com/feed",
            "last_fetched": "2026-01-01T00:00:00+00:00",
        })

        assert len(articles) == 2
        assert articles[0]["title"] == "Article 1"
        assert articles[1]["title"] == "Article 2"
        assert mock_summarize.call_count == 2

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_retries_pending(self, mock_parse, mock_summarize):
        from reader.cache import save_cache
        save_cache("https://example.com/feed", {
            "e1": {
                "title": "Pending Title",
                "link": "https://example.com/pending",
                "content": "Pending content",
                "published": "2026/03/29",
            }
        }, self.cache_dir)

        mock_parse.return_value = self._make_feed_result([
            self._make_entry("e1"),
        ])
        mock_summarize.return_value = "- リトライ要約"

        from reader.main import process_feed
        runner = MagicMock()
        articles, errors = await process_feed(runner, {"url": "https://example.com/feed"})

        assert len(articles) == 1
        assert articles[0]["title"] == "Pending Title"
        assert articles[0]["summary"] == "- リトライ要約"

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_respects_max_articles(self, mock_parse, mock_summarize):
        entries = [self._make_entry(f"e{i}", f"Article {i}") for i in range(10)]
        mock_parse.return_value = self._make_feed_result(entries)
        mock_summarize.return_value = "- 要約"

        from reader.main import process_feed
        runner = MagicMock()
        articles, errors = await process_feed(runner, {"url": "https://example.com/feed", "max_articles": 2})

        assert len(articles) == 2
        assert mock_summarize.call_count == 2

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_limit_caps_max_articles(self, mock_parse, mock_summarize):
        entries = [self._make_entry(f"e{i}", f"Article {i}") for i in range(10)]
        mock_parse.return_value = self._make_feed_result(entries)
        mock_summarize.return_value = "- 要約"

        from reader.main import process_feed
        articles, _ = await process_feed(
            MagicMock(), {"url": "https://example.com/feed", "max_articles": 5}, limit=1
        )

        assert len(articles) == 1
        assert mock_summarize.call_count == 1

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_summarize_error_sets_pending(self, mock_parse, mock_summarize):
        mock_parse.return_value = self._make_feed_result([
            self._make_entry("e1", "Fail Article"),
        ])
        mock_summarize.side_effect = Exception("API Error")

        from reader.main import process_feed
        runner = MagicMock()
        articles, errors = await process_feed(runner, {"url": "https://example.com/feed"})

        assert len(articles) == 0

        # キャッシュにリトライ対象のデータが保存されていることを確認
        from reader.cache import load_cache
        cache = load_cache("https://example.com/feed", self.cache_dir)
        assert cache["e1"]["title"] == "Fail Article"
        assert "status" not in cache["e1"]
        # 要約失敗は通知用エラーとして返し、生の例外メッセージは含めない
        assert errors == ["要約に失敗しました（1件、Exception）: https://example.com/feed"]

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_summarize_api_error_reports_code_and_status(self, mock_parse, mock_summarize):
        import httpx2
        from openai import APIStatusError

        mock_parse.return_value = self._make_feed_result([
            self._make_entry("e1", "Article 1"),
            self._make_entry("e2", "Article 2"),
        ])
        mock_summarize.side_effect = APIStatusError(
            "credits depleted",
            response=httpx2.Response(402, request=httpx2.Request("POST", "https://openrouter.ai/api/v1")),
            body={"code": 402, "message": "credits depleted"},
        )

        from reader.main import process_feed
        articles, errors = await process_feed(MagicMock(), {"url": "https://example.com/feed"})

        assert articles == []
        assert errors == ["要約に失敗しました（2件、APIStatusError 402）: https://example.com/feed"]

    @pytest.mark.asyncio
    @patch("reader.sources.rss.feedparser.parse")
    async def test_bozo_feed_with_no_entries(self, mock_parse):
        feed = self._make_feed_result([], bozo=True)
        mock_parse.return_value = feed

        from reader.main import process_feed
        runner = MagicMock()
        articles, errors = await process_feed(runner, {"url": "https://example.com/broken"})

        # RSS の一時的な取得失敗は通知しない（既存挙動を維持）
        assert articles == []
        assert errors == []

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_skips_old_articles_by_last_fetched(self, mock_parse, mock_summarize):
        """last_fetched より古い記事はスキップされる。"""
        from time import struct_time

        old_entry = self._make_entry("e1", "Old Article")
        old_entry["published_parsed"] = struct_time((2026, 3, 1, 0, 0, 0, 0, 0, 0))

        new_entry = self._make_entry("e2", "New Article")
        new_entry["published_parsed"] = struct_time((2026, 3, 20, 0, 0, 0, 0, 0, 0))

        mock_parse.return_value = self._make_feed_result([old_entry, new_entry])
        mock_summarize.return_value = "- 要約"

        from reader.main import process_feed
        runner = MagicMock()
        articles, errors = await process_feed(runner, {
            "url": "https://example.com/feed",
            "last_fetched": "2026-03-10T00:00:00+00:00",
        })

        assert len(articles) == 1
        assert articles[0]["title"] == "New Article"
        assert mock_summarize.call_count == 1

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_no_last_fetched_limits_to_one(self, mock_parse, mock_summarize):
        """last_fetched が設定されていない（新規追加）場合は最新1件のみ処理する。"""
        from time import struct_time

        # フィードは最新順（フィードの先頭が最新）でエントリを返す想定
        entries = [self._make_entry(f"e{i}", f"Article {i}") for i in range(5)]
        for i, entry in enumerate(entries):
            # entries[0] が最新 (Jan 5)、entries[4] が最古 (Jan 1) の降順
            entry["published_parsed"] = struct_time((2020, 1, 5 - i, 0, 0, 0, 0, 0, 0))

        mock_parse.return_value = self._make_feed_result(entries)
        mock_summarize.return_value = "- 要約"

        from reader.main import process_feed
        runner = MagicMock()
        articles, errors = await process_feed(runner, {"url": "https://example.com/feed"})

        assert len(articles) == 1
        assert mock_summarize.call_count == 1
        # フィード先頭（最新）の記事が処理されること
        assert articles[0]["title"] == "Article 0"

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_prefers_title_from_feed_md_when_present(self, mock_parse, mock_summarize):
        mock_parse.return_value = self._make_feed_result(
            [self._make_entry("e1", "Article 1")],
            feed_title="Fetched Feed Title",
        )
        mock_summarize.return_value = "- 要約"

        from reader.main import process_feed
        runner = MagicMock()
        articles, errors = await process_feed(runner, {
            "url": "https://example.com/feed",
            "title": "Configured Feed Title",
        })

        assert len(articles) == 1
        assert articles[0]["feed_title"] == "Configured Feed Title"

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_blank_title_in_feed_md_falls_back_to_feed_title(self, mock_parse, mock_summarize):
        mock_parse.return_value = self._make_feed_result(
            [self._make_entry("e1", "Article 1")],
            feed_title="Fetched Feed Title",
        )
        mock_summarize.return_value = "- 要約"

        from reader.main import process_feed
        runner = MagicMock()
        articles, errors = await process_feed(runner, {
            "url": "https://example.com/feed",
            "title": "   ",
        })

        assert len(articles) == 1
        assert articles[0]["feed_title"] == "Fetched Feed Title"

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_pending_retried_even_if_older_than_last_fetched(self, mock_parse, mock_summarize):
        """キャッシュに存在する記事は last_fetched より古くてもリトライされる。"""
        from reader.cache import save_cache
        save_cache("https://example.com/feed", {
            "e1": {
                "title": "Old Pending",
                "link": "https://example.com/old",
                "content": "Old content",
                "published": "2026/01/01",
            }
        }, self.cache_dir)

        from time import struct_time
        entry = self._make_entry("e1")
        entry["published_parsed"] = struct_time((2026, 1, 1, 0, 0, 0, 0, 0, 0))

        mock_parse.return_value = self._make_feed_result([entry])
        mock_summarize.return_value = "- リトライ要約"

        from reader.main import process_feed
        runner = MagicMock()
        articles, errors = await process_feed(runner, {
            "url": "https://example.com/feed",
            "last_fetched": "2026-03-01T00:00:00+00:00",
        })

        assert len(articles) == 1
        assert articles[0]["title"] == "Old Pending"

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_passes_importance_to_summarize(self, mock_parse, mock_summarize):
        """feed_info の importance が summarize に渡される。"""
        mock_parse.return_value = self._make_feed_result([self._make_entry("e1", "Article 1")])
        mock_summarize.return_value = "要約"

        from reader.main import process_feed
        runner = MagicMock()
        await process_feed(runner, {"url": "https://example.com/feed", "importance": "low"})

        assert mock_summarize.await_args.kwargs["importance"] == "low"

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_defaults_importance_to_normal(self, mock_parse, mock_summarize):
        """importance 未設定なら normal が summarize に渡される。"""
        mock_parse.return_value = self._make_feed_result([self._make_entry("e1", "Article 1")])
        mock_summarize.return_value = "- 要約"

        from reader.main import process_feed
        runner = MagicMock()
        await process_feed(runner, {"url": "https://example.com/feed"})

        assert mock_summarize.await_args.kwargs["importance"] == "normal"

    @pytest.mark.asyncio
    @patch("reader.main.summarize", new_callable=AsyncMock)
    @patch("reader.sources.rss.feedparser.parse")
    async def test_articles_without_date_not_skipped(self, mock_parse, mock_summarize):
        """投稿日が無い記事は last_fetched があってもスキップされない。"""
        entry = self._make_entry("e1", "No Date Article")
        # published_parsed も updated_parsed も無い

        mock_parse.return_value = self._make_feed_result([entry])
        mock_summarize.return_value = "- 要約"

        from reader.main import process_feed
        runner = MagicMock()
        articles, errors = await process_feed(runner, {
            "url": "https://example.com/feed",
            "last_fetched": "2026-03-01T00:00:00+00:00",
        })

        assert len(articles) == 1
