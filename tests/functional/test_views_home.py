import json
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import pytest
from flask.testing import FlaskClient
from markupsafe import escape
from sqlalchemy import delete

from app.database import db
from app.database.models import Blogpost, Request


def test_robots(test_client: FlaskClient):
    with test_client.get("/robots.txt") as response:
        assert response.status_code == 200


def test_sitemap(test_client: FlaskClient):
    response = test_client.get("/sitemap.xml")
    assert response.status_code == 200


class TestBase:
    def test_header(self, test_client: FlaskClient):
        response = test_client.get("/")
        assert response.status_code == 200
        assert b'<h1 id="typeit"' in response.get_data()
        assert b'<button class="nav-toggle"' in response.get_data()
        assert b'<nav class="nav"' in response.get_data()

    def test_footer(self, test_client: FlaskClient):
        response = test_client.get("/")
        assert response.status_code == 200
        assert b'<div id="made-with"' in response.get_data()
        assert b'<div id="copyright"' in response.get_data()
        assert b'<div id="login"' in response.get_data()

    def test_footer_login(self, test_client: FlaskClient):
        response = test_client.get("/")
        assert response.status_code == 200
        assert b"href='/auth/login'>Login" in response.get_data()

    @pytest.mark.usefixtures("authenticated_user")
    def test_footer_logout(self, test_client: FlaskClient):
        response = test_client.get("/")
        assert response.status_code == 200
        assert b"href='/auth/logout'>Logout" in response.get_data()


class TestIndex:
    def test_index(self, test_client: FlaskClient):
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

    @pytest.mark.parametrize(
        ("path", "title"), [("/about", "About me"), ("/now", "Now")]
    )
    def test_placeholder_pages(
        self, test_client: FlaskClient, path: str, title: str
    ) -> None:
        response = test_client.get(path)

        assert response.status_code == 200
        assert response.content_type.startswith("text/html")
        assert f"<h1>{title}</h1>" in response.text
        assert '<nav class="nav"' in response.text

    def test_index_post(self, test_client: FlaskClient):
        response = test_client.post("/")
        assert response.status_code == 405


class TestStats:
    def test_logged_path_is_escaped(self, test_client, request):
        """A visitor's logged URL must display as text when an admin reads stats."""
        path = "/escaping-regression/<b title=\"quotes & 'apostrophes'\">marker</b>"
        try:
            response = test_client.get(quote(path, safe="/"))
            assert response.status_code == 404
            logged_request = Request.query.filter_by(path=path).first()
            assert logged_request is not None

            date = logged_request.date.date()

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
            Request.query.filter_by(path=path).delete()
            db.session.commit()

    def test_chart_data_remains_json(self, test_client, authenticated_user):
        """HTML escaping must not turn the chart's JSON into HTML entities."""
        date = datetime.now(timezone.utc).date()
        response = test_client.get(
            "/stats",
            query_string={
                "start": (date - timedelta(days=1)).isoformat(),
                "end": (date + timedelta(days=1)).isoformat(),
            },
        )
        assert response.status_code == 200
        chart_json = response.text.split("window.userChartData = ", 1)[1].split(
            "</script>", 1
        )[0]
        hits, unique_hits = json.loads(chart_json)
        for series in (hits, unique_hits):
            assert any(
                point["x"] == date.isoformat() and point["y"] >= 1
                for point in series
            )

    def test_stats_redirect(self, test_client: FlaskClient):
        response = test_client.get("/stats")
        assert response.status_code == 302
        assert "/auth/login" in response.headers["Location"]

    @pytest.mark.usefixtures("authenticated_user")
    def test_stats(self, test_client: FlaskClient):
        response = test_client.get("/stats")
        assert response.status_code == 200
        assert b"Stats" in response.get_data()
        assert b'<form id="dateinput"' in response.get_data()
        assert b'<div id="hits"' in response.get_data()
        assert b'<div id="unique"' in response.get_data()
        assert b'<div id="chart"' in response.get_data()
        assert b"<table>" in response.get_data()

    @pytest.mark.usefixtures("authenticated_user")
    def test_stats_with_data(self, test_client: FlaskClient):
        DATA = {"start": "2023-01-01", "end": "2023-01-14"}
        response = test_client.get("/stats", query_string=DATA)
        assert response.status_code == 200
        assert b"Stats" in response.get_data()
        assert b'name="start" value="2023-01-01"' in response.get_data()
        assert b'name="end" value="2023-01-14"' in response.get_data()
