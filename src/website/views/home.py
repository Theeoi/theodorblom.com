"""Views for the / url."""

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import cast

import yaml
from flask import (
    Blueprint,
    current_app,
    render_template,
    request,
    send_from_directory,
)
from flask_login import current_user, login_required
from jinja2_fragments.flask import render_block
from markdown import markdown
from markupsafe import Markup
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.database import db
from app.database.models import Blogpost, Request, User
from github_notes import get_cached_note
from stats import statistics

home = Blueprint("home", __name__, url_prefix="", static_folder="../static")


@home.route("/")
def index():
    """Definition of the / site."""
    try:
        latest_posts = db.session.scalars(
            select(Blogpost)
            .where(Blogpost.published.is_(True))
            .order_by(Blogpost.date_created.desc(), Blogpost.id.desc())
            .limit(3)
        ).all()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Could not load recent blogposts.")
        latest_posts = []

    return render_template(
        "pages/home/index.html.jinja",
        user=current_user,
        latest_posts=latest_posts,
    )


@home.put("/_user-nav")
def user_nav():
    return render_block(
        "components/_nav.html.jinja", "user_nav", user=current_user
    )


@home.put("/_admin-nav")
@login_required
def admin_nav():
    return render_block("components/_nav.html.jinja", "admin_nav")


@home.route("/robots.txt")
@home.route("/sitemap.xml")
def static_from_root():
    if home.static_folder is None:
        raise RuntimeError("Home blueprint has no static folder.")
    return send_from_directory(home.static_folder, request.path[1:])


@home.route("/readyz")
def site_ready():
    try:
        for bind, column in (
            (None, Request.index),
            ("auth", User.id),
            ("blog", Blogpost.id),
        ):
            engine = db.engines[bind]
            database = engine.url.database
            if not database:
                raise sqlite3.OperationalError("No SQLite database configured")
            statement = (
                select(column)
                .limit(1)
                .compile(
                    dialect=engine.dialect,
                    compile_kwargs={"literal_binds": True},
                )
            )
            uri = f"{Path(database).resolve().as_uri()}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as conn:
                conn.execute(str(statement)).fetchone()
    except sqlite3.Error, SQLAlchemyError, KeyError, OSError, ValueError:
        return {"status": "unavailable"}, 503, {"Cache-Control": "no-store"}
    return {"status": "ready"}, 200, {"Cache-Control": "no-store"}


@home.route("/stats")
@login_required
def stats():
    """Definition of the /stats page."""
    start = request.args.get("start", None)
    end = request.args.get("end", None)

    if start and end is not None:
        start_date = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=UTC)
        end_date = datetime.strptime(end, "%Y-%m-%d").replace(tzinfo=UTC)
    else:
        current_date = datetime.now(UTC)
        start_date = current_date - timedelta(days=7)
        end_date = current_date

    end_date = end_date.replace(hour=23, minute=59, second=59)

    stats: dict[str, object] = {}

    stats["routes"] = statistics.get_routes_data(start_date, end_date)
    stats["chart_data"] = statistics.get_chart_data(start_date, end_date)
    stats["hits"] = sum(cast(int, route.hits) for route in stats["routes"])
    stats["unique_users"] = statistics.get_unique_visitors(start_date, end_date)

    return render_template(
        "pages/home/stats.html.jinja",
        user=current_user,
        start_date=str(start_date.date()),
        end_date=str(end_date.date()),
        stats=stats,
    )


@home.route("/about")
def about():
    """Definition of the /about site."""

    return render_template(
        "pages/placeholder.html.jinja", user=current_user, title="About me"
    )


def _parse_now_note(note: str) -> tuple[str, date, str] | None:
    lines = note.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return None

    frontmatter_end = next(
        (i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"),
        None,
    )
    if frontmatter_end is None:
        return None
    try:
        decoded = cast(
            object, yaml.safe_load("".join(lines[1:frontmatter_end]))
        )
    except (ValueError, yaml.YAMLError):
        return None
    if not isinstance(decoded, dict):
        return None
    metadata = cast(dict[str, object], decoded)
    last_modified = metadata.get("last_modified")
    if not isinstance(last_modified, date):
        return None

    body = lines[frontmatter_end + 1 :]
    while body and not body[0].strip():
        _ = body.pop(0)
    if not body or not body[0].startswith("# "):
        return None
    title = body.pop(0)[2:].strip()
    if not title:
        return None
    return title, last_modified, "".join(body)


@home.route("/now")
def now():
    """Definition of the /now site."""
    config = cast(Mapping[str, object], current_app.config)
    repo = config.get("NOW_GITHUB_REPO")
    note_path = config.get("NOW_GITHUB_PATH")
    token = config.get("NOW_GITHUB_TOKEN")
    cache_path = Path(current_app.instance_path) / "now-cache.json"
    note = get_cached_note(
        repo=repo if isinstance(repo, str) else "",
        note_path=note_path if isinstance(note_path, str) else "",
        token=token if isinstance(token, str) else None,
        cache_path=cache_path,
        is_valid=lambda note: _parse_now_note(note) is not None,
    )
    parsed = _parse_now_note(note or "")
    if note is not None and parsed is None:
        current_app.logger.warning("Could not parse the cached /now note.")
    title, last_modified, content = parsed or (None, None, None)
    rendered = (
        Markup(
            markdown(
                content,
                extensions=["toc", "fenced_code", "codehilite", "sane_lists"],
            )
        )
        if content is not None
        else None
    )

    return (
        render_template(
            "pages/home/now.html.jinja",
            user=current_user,
            title=title,
            last_modified=last_modified,
            content=rendered,
        ),
        200 if parsed is not None else 503,
    )
