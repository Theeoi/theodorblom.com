import json
import os
import time
from collections.abc import MutableMapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event
from typing import cast
from urllib.parse import quote

import pytest
from flask.testing import FlaskClient
from markupsafe import escape
from sqlalchemy import delete, select

from app.database import db
from app.database.models import Blogpost, Request


def test_robots(test_client: FlaskClient) -> None:
    with test_client.get("/robots.txt") as response:
        assert response.status_code == 200


def test_sitemap(test_client: FlaskClient) -> None:
    response = test_client.get("/sitemap.xml")
    assert response.status_code == 200


class TestBase:
    def test_header(self, test_client: FlaskClient) -> None:
        response = test_client.get("/")
        assert response.status_code == 200
        assert b'<h1 id="typeit"' in response.get_data()
        assert b'<button class="nav-toggle"' in response.get_data()
        assert b'<nav class="nav"' in response.get_data()

    def test_footer(self, test_client: FlaskClient) -> None:
        response = test_client.get("/")
        assert response.status_code == 200
        assert b'<div id="made-with"' in response.get_data()
        assert b'<div id="copyright"' in response.get_data()
        assert b'<div id="login"' in response.get_data()

    def test_footer_login(self, test_client: FlaskClient) -> None:
        response = test_client.get("/")
        assert response.status_code == 200
        assert b"href='/auth/login'>Login" in response.get_data()

    @pytest.mark.usefixtures("authenticated_user")
    def test_footer_logout(self, test_client: FlaskClient) -> None:
        response = test_client.get("/")
        assert response.status_code == 200
        assert b"href='/auth/logout'>Logout" in response.get_data()


class TestIndex:
    def test_index(self, test_client: FlaskClient) -> None:
        response = test_client.get("/")
        assert response.status_code == 200
        assert b"/img/landing.jpg" in response.get_data()
        assert b'<h1 id="typeit">Theodor Blom</h1>' in response.get_data()

    def test_index_shows_three_newest_published_posts(
        self, test_client: FlaskClient
    ) -> None:
        posts: list[Blogpost] = []
        for slug, date, published in (
            ("oldest", datetime(2026, 1, 1), True),
            ("tie-first", datetime(2026, 1, 3), True),
            ("tie-second", datetime(2026, 1, 3), True),
            ("next-newest", datetime(2026, 1, 2), True),
            ("newest-draft", datetime(2026, 1, 4), False),
        ):
            post = Blogpost()
            post.title = slug
            post.slug = slug
            post.tags = "test"
            post.content = "test"
            post.published = published
            post.date_created = date
            posts.append(post)

        db.session.add_all(posts)
        db.session.commit()

        try:
            response = test_client.get("/")

            assert response.status_code == 200
            links = [
                f'href="/blog/post/{slug}"'
                for slug in ("tie-second", "tie-first", "next-newest")
            ]
            assert [response.text.index(link) for link in links] == sorted(
                response.text.index(link) for link in links
            )
            assert "oldest" not in response.text
            assert "newest-draft" not in response.text
        finally:
            _ = db.session.execute(
                delete(Blogpost).where(
                    Blogpost.slug.in_([post.slug for post in posts])
                )
            )
            db.session.commit()

    def test_homepage_renders_when_blog_table_is_missing(
        self, file_db_client: FlaskClient
    ) -> None:
        with (
            file_db_client.application.app_context(),
            db.engines["blog"].begin() as connection,
        ):
            _ = connection.exec_driver_sql("DROP TABLE blogpost")

        response = file_db_client.get("/")

        assert response.status_code == 200
        assert b"Get in Touch" in response.get_data()
        assert b'class="blogpost-card"' not in response.get_data()

    @pytest.mark.parametrize(("path", "title"), [("/about", "About me")])
    def test_placeholder_pages(
        self, test_client: FlaskClient, path: str, title: str
    ) -> None:
        response = test_client.get(path)

        assert response.status_code == 200
        assert response.content_type.startswith("text/html")
        assert f"<h1>{title}</h1>" in response.text
        assert '<nav class="nav"' in response.text

    def test_index_post(self, test_client: FlaskClient) -> None:
        response = test_client.post("/")
        assert response.status_code == 405


class TestNow:
    repo: str = "theo/private-notes"
    note_path: str = "website/now.md"
    old_note: str = """---
last_modified: 2027-01-01
---

# Cached note
test content
    """
    new_note: str = """---
last_modified: 2027-01-02
---

# Updated note
test content
    """

    def configure(self, client: FlaskClient) -> Path:
        app = client.application
        config = cast(MutableMapping[str, object], app.config)
        config.update(
            NOW_GITHUB_REPO=self.repo,
            NOW_GITHUB_PATH=self.note_path,
            NOW_GITHUB_TOKEN="test-token",
        )
        return Path(app.instance_path) / "now-cache.json"

    def cache(self, client: FlaskClient, *, note: str, age: int) -> Path:
        path = self.configure(client)
        _ = path.write_text(
            json.dumps(
                {
                    "source": {
                        "repo": self.repo,
                        "path": self.note_path,
                    },
                    "note": note,
                    "fetched_at": time.time() - age,
                    "retry_at": 0,
                }
            ),
            encoding="utf-8",
        )
        return path

    @staticmethod
    def mock_github(
        monkeypatch: pytest.MonkeyPatch,
        *,
        started: Event | None = None,
        release: Event | None = None,
        body: str = "# Updated note",
        status: int = 200,
    ) -> list[int]:
        calls: list[int] = []

        class FakeResponse:
            def __init__(self) -> None:
                self.status: int = status

            def read(self, _limit: int) -> bytes:
                return body.encode()

        class FakeConnection:
            def __init__(self, _host: str, timeout: int) -> None:
                assert timeout == 5

            def request(self, *_args: object, **_kwargs: object) -> None:
                calls.append(1)
                if started:
                    started.set()
                if release:
                    assert release.wait(2)

            def getresponse(self) -> FakeResponse:
                return FakeResponse()

            def close(self) -> None:
                pass

        monkeypatch.setattr("github_notes.main.HTTPSConnection", FakeConnection)
        return calls

    @staticmethod
    def watch_cache_write(
        monkeypatch: pytest.MonkeyPatch, cache_path: Path, written: Event
    ) -> None:
        replace = os.replace

        def notify_after_replace(
            source: str | os.PathLike[str], target: str | os.PathLike[str]
        ) -> None:
            replace(source, target)
            if Path(target) == cache_path:
                written.set()

        monkeypatch.setattr(os, "replace", notify_after_replace)

    def test_now_renders_fresh_cache_without_fetching(
        self, file_db_client: FlaskClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _ = self.cache(file_db_client, note=self.old_note, age=30 * 60)
        calls = self.mock_github(monkeypatch)

        response = file_db_client.get("/now")

        assert response.status_code == 200
        assert "<h1>Cached note</h1>" in response.text
        assert not calls

    @pytest.mark.parametrize(
        "note",
        [
            pytest.param(
                "---\nlast_modified: 2027-01-01\n# Cached note\nbody\n",
                id="unclosed-frontmatter",
            ),
            pytest.param(
                "---\nlast_modified: [\n---\n\n# Cached note\nbody\n",
                id="invalid-yaml",
            ),
            pytest.param(
                "---\n- 2027-01-01\n---\n\n# Cached note\nbody\n",
                id="non-mapping-frontmatter",
            ),
            pytest.param(
                "---\nlast_modified: not-a-date\n---\n\n# Cached note\nbody\n",
                id="invalid-date",
            ),
            pytest.param(
                "---\nlast_modified: 2026-02-30\n---\n\n# Cached note\nbody\n",
                id="impossible-date",
            ),
            pytest.param(
                "---\nlast_modified: 2027-01-01\n---\n\nbody\n",
                id="missing-h1",
            ),
            pytest.param(
                "---\nlast_modified: 2027-01-01\n---\n\n# \nbody\n",
                id="empty-h1",
            ),
        ],
    )
    def test_now_returns_503_for_malformed_note(
        self,
        file_db_client: FlaskClient,
        monkeypatch: pytest.MonkeyPatch,
        note: str,
    ) -> None:
        _ = self.cache(file_db_client, note=note, age=30 * 60)
        calls = self.mock_github(monkeypatch)

        response = file_db_client.get("/now")

        assert response.status_code == 503
        assert b"temporarily unavailable" in response.get_data().lower()
        assert not calls

    def test_now_serves_stale_cache_while_refreshing(
        self, file_db_client: FlaskClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache_path = self.cache(
            file_db_client, note=self.old_note, age=2 * 60 * 60
        )
        started, release = Event(), Event()
        cache_written = Event()
        self.watch_cache_write(monkeypatch, cache_path, cache_written)
        calls = self.mock_github(
            monkeypatch, started=started, release=release, body=self.new_note
        )
        app = file_db_client.application

        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                response_future = pool.submit(
                    lambda: app.test_client().get("/now")
                )
                response = response_future.result(timeout=1)
                assert response.status_code == 200
                assert "<h1>Cached note</h1>" in response.text
                assert started.wait(1)
            finally:
                release.set()

        assert calls == [1]
        assert cache_written.wait(1)
        assert (
            json.loads(cache_path.read_text(encoding="utf-8"))["note"]
            == self.new_note
        )
        response = file_db_client.get("/now")
        assert response.status_code == 200
        assert "<h1>Updated note</h1>" in response.text
        assert calls == [1]

    def test_now_returns_503_while_populating_missing_cache(
        self, file_db_client: FlaskClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache_path = self.configure(file_db_client)
        started, release = Event(), Event()
        cache_written = Event()
        self.watch_cache_write(monkeypatch, cache_path, cache_written)
        calls = self.mock_github(
            monkeypatch, started=started, release=release, body=self.new_note
        )
        app = file_db_client.application

        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                response_future = pool.submit(
                    lambda: app.test_client().get("/now")
                )
                response = response_future.result(timeout=1)
                assert response.status_code == 503
                assert started.wait(1)
            finally:
                release.set()

        assert calls == [1]
        assert cache_written.wait(1)
        assert (
            json.loads(cache_path.read_text(encoding="utf-8"))["note"]
            == self.new_note
        )
        response = file_db_client.get("/now")
        assert response.status_code == 200
        assert "<h1>Updated note</h1>" in response.text

    def test_now_keeps_stale_cache_when_refresh_fails(
        self, file_db_client: FlaskClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache_path = self.cache(
            file_db_client, note=self.old_note, age=2 * 60 * 60
        )
        original_cache = cast(
            dict[str, object],
            json.loads(cache_path.read_text(encoding="utf-8")),
        )
        cache_written = Event()
        self.watch_cache_write(monkeypatch, cache_path, cache_written)
        calls = self.mock_github(monkeypatch, status=503)

        response = file_db_client.get("/now")
        assert response.status_code == 200
        assert "<h1>Cached note</h1>" in response.text
        assert cache_written.wait(1)
        updated_cache = cast(
            dict[str, object],
            json.loads(cache_path.read_text(encoding="utf-8")),
        )
        assert updated_cache["note"] == self.old_note
        assert updated_cache["fetched_at"] == original_cache["fetched_at"]
        assert isinstance(updated_cache["retry_at"], (int, float))
        assert updated_cache["retry_at"] > time.time()

        response = file_db_client.get("/now")
        assert response.status_code == 200
        assert "<h1>Cached note</h1>" in response.text
        assert calls == [1]

    def test_now_keeps_stale_cache_when_downloaded_note_is_invalid(
        self, file_db_client: FlaskClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache_path = self.cache(
            file_db_client, note=self.old_note, age=2 * 60 * 60
        )
        original_cache = cast(
            dict[str, object],
            json.loads(cache_path.read_text(encoding="utf-8")),
        )
        cache_written = Event()
        self.watch_cache_write(monkeypatch, cache_path, cache_written)
        invalid_note = "---\nlast_modified: 2027-01-03\n---\n\nNo title\n"
        calls = self.mock_github(monkeypatch, body=invalid_note)

        response = file_db_client.get("/now")

        assert response.status_code == 200
        assert "<h1>Cached note</h1>" in response.text
        assert cache_written.wait(1)
        updated_cache = cast(
            dict[str, object],
            json.loads(cache_path.read_text(encoding="utf-8")),
        )
        assert updated_cache["note"] == self.old_note
        assert updated_cache["fetched_at"] == original_cache["fetched_at"]
        assert isinstance(updated_cache["retry_at"], (int, float))
        assert updated_cache["retry_at"] > time.time()
        assert calls == [1]

    def test_now_cools_down_after_failure_without_cached_note(
        self, file_db_client: FlaskClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache_path = self.configure(file_db_client)
        cache_written = Event()
        self.watch_cache_write(monkeypatch, cache_path, cache_written)
        calls = self.mock_github(monkeypatch, status=503)

        response = file_db_client.get("/now")

        assert response.status_code == 503
        assert cache_written.wait(1)
        failed_cache = cast(
            dict[str, object],
            json.loads(cache_path.read_text(encoding="utf-8")),
        )
        assert failed_cache["note"] is None
        assert isinstance(failed_cache["retry_at"], (int, float))
        assert failed_cache["retry_at"] > time.time()

        response = file_db_client.get("/now")
        assert response.status_code == 503
        assert calls == [1]

    def test_now_does_not_start_a_second_refresh(
        self, file_db_client: FlaskClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache_path = self.cache(
            file_db_client, note=self.old_note, age=2 * 60 * 60
        )
        started, release = Event(), Event()
        cache_written = Event()
        self.watch_cache_write(monkeypatch, cache_path, cache_written)
        calls = self.mock_github(
            monkeypatch, started=started, release=release, body=self.new_note
        )
        app = file_db_client.application

        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                first = pool.submit(lambda: app.test_client().get("/now"))
                assert started.wait(1)
                second = pool.submit(lambda: app.test_client().get("/now"))
                response = second.result(timeout=1)
                assert response.status_code == 200
                assert "<h1>Cached note</h1>" in response.text
            finally:
                release.set()
            assert first.result(timeout=1).status_code == 200

        assert calls == [1]
        assert cache_written.wait(1)


class TestStats:
    def test_logged_path_is_escaped(
        self, test_client: FlaskClient, request: pytest.FixtureRequest
    ) -> None:
        """A visitor's logged URL must display as text when an admin reads stats."""
        path = "/escaping-regression/<b title=\"quotes & 'apostrophes'\">marker</b>"
        try:
            response = test_client.get(quote(path, safe="/"))
            assert response.status_code == 404
            logged_request = db.session.scalar(
                select(Request).where(Request.path == path)
            )
            assert logged_request is not None
            timestamp = logged_request.date
            assert timestamp is not None
            date = timestamp.date()

            # Authenticate only after the anonymous request has been recorded.
            request.getfixturevalue("authenticated_user")
            response = test_client.get(
                "/stats",
                query_string={
                    "start": (date - timedelta(days=1)).isoformat(),
                    "end": (date + timedelta(days=1)).isoformat(),
                },
            )
            assert response.status_code == 200
            assert f"<td>{escape(path)}</td>" in response.text
            assert path not in response.text
        finally:
            _ = Request.query.filter_by(path=path).delete()
            db.session.commit()

    def test_stats_redirect(self, test_client: FlaskClient) -> None:
        response = test_client.get("/stats")
        assert response.status_code == 302
        assert "/auth/login" in response.headers["Location"]

    @pytest.mark.usefixtures("authenticated_user")
    def test_stats(self, test_client: FlaskClient) -> None:
        response = test_client.get("/stats")
        assert response.status_code == 200
        assert b"Stats" in response.get_data()
        assert b'<form id="dateinput"' in response.get_data()
        assert b'<div id="hits"' in response.get_data()
        assert b'<div id="unique"' in response.get_data()
        assert b'<div id="chart"' in response.get_data()
        assert b"<table>" in response.get_data()

    @pytest.mark.usefixtures("authenticated_user")
    def test_stats_with_data(self, test_client: FlaskClient) -> None:
        DATA = {"start": "2023-01-01", "end": "2023-01-14"}
        response = test_client.get("/stats", query_string=DATA)
        assert response.status_code == 200
        assert b"Stats" in response.get_data()
        assert b'name="start" value="2023-01-01"' in response.get_data()
        assert b'name="end" value="2023-01-14"' in response.get_data()
