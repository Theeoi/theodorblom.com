"""Views for the / url."""

import fcntl
import json
import os
import sqlite3
import tempfile
from collections.abc import Mapping
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from threading import Thread
from typing import BinaryIO, cast
from urllib.parse import quote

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
from stats import statistics

home = Blueprint("home", __name__, url_prefix="", static_folder="../static")
NOW_CACHE_TTL = 3600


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


def _read_now_cache(
    cache_path: Path, source: dict[str, str]
) -> tuple[str | None, float | None, float | None]:
    try:
        decoded = cast(
            object,
            json.loads(cache_path.read_text(encoding="utf-8")),
        )
    except OSError, ValueError:
        return None, None, None

    if not isinstance(decoded, dict):
        return None, None, None

    cache = cast(dict[str, object], decoded)
    if cache.get("source") != source:
        return None, None, None
    note = cache.get("note")
    fetched_at = cache.get("fetched_at")
    retry_at = cache.get("retry_at")
    return (
        note if isinstance(note, str) else None,
        float(fetched_at) if isinstance(fetched_at, (int, float)) else None,
        float(retry_at) if isinstance(retry_at, (int, float)) else None,
    )


def _write_now_cache(cache_path: Path, record: dict[str, object]) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=cache_path.parent, delete=False
        ) as temp:
            json.dump(record, temp)
            temp_path = temp.name
        os.replace(temp_path, cache_path)
    except OSError:
        pass


def _refresh_now_cache(
    repo: str,
    note_path: str,
    token: str,
    cache_path: Path,
    source: dict[str, str],
    lock_file: BinaryIO,
) -> None:
    try:
        note, fetched_at, retry_at = _read_now_cache(cache_path, source)
        now_ts = datetime.now(UTC).timestamp()
        if (
            note is not None
            and fetched_at is not None
            and now_ts - fetched_at < NOW_CACHE_TTL
        ) or (retry_at is not None and now_ts < retry_at):
            return

        record: dict[str, object]
        try:
            owner, repository = repo.split("/", 1)
            api_path = (
                f"/repos/{quote(owner, safe='')}/{quote(repository, safe='')}"
                f"/contents/{quote(note_path.lstrip('/'), safe='/')}"
            )
            conn = HTTPSConnection("api.github.com", timeout=5)
            try:
                conn.request(
                    "GET",
                    api_path,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/vnd.github.raw+json",
                        "User-Agent": "theodorblom.com",
                    },
                )
                response = conn.getresponse()
                body = response.read(256 * 1024 + 1)
                if response.status != 200 or len(body) > 256 * 1024:
                    raise OSError("GitHub note request failed")
                refreshed_note = body.decode("utf-8")
            finally:
                conn.close()
        except OSError, UnicodeError, ValueError, HTTPException:
            record = {
                "source": source,
                "note": note,
                "fetched_at": fetched_at,
                "retry_at": datetime.now(UTC).timestamp() + NOW_CACHE_TTL,
            }
        else:
            record = {
                "source": source,
                "note": refreshed_note,
                "fetched_at": datetime.now(UTC).timestamp(),
                "retry_at": 0,
            }
        _write_now_cache(cache_path, record)
    finally:
        lock_file.close()


def _get_now_note() -> str | None:
    config = cast(Mapping[str, object], current_app.config)
    repo = config.get("NOW_GITHUB_REPO")
    note_path = config.get("NOW_GITHUB_PATH")
    token = config.get("NOW_GITHUB_TOKEN")
    cache_path = Path(current_app.instance_path) / "now-cache.json"
    source = (
        {"repo": repo, "path": note_path}
        if isinstance(repo, str) and isinstance(note_path, str)
        else {}
    )
    note, fetched_at, retry_at = _read_now_cache(cache_path, source)
    owner, separator, repository = (
        repo.partition("/") if isinstance(repo, str) else ("", "", "")
    )
    now_ts = datetime.now(UTC).timestamp()
    refresh_due = (
        note is None
        or fetched_at is None
        or now_ts - fetched_at >= NOW_CACHE_TTL
    ) and (retry_at is None or now_ts >= retry_at)
    if not (
        separator
        and owner
        and repository
        and isinstance(note_path, str)
        and isinstance(token, str)
        and token
        and refresh_due
    ):
        return note

    lock_file: BinaryIO | None = None
    try:
        lock_file = cache_path.with_name("now-cache.lock").open("a+b")
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        Thread(
            target=_refresh_now_cache,
            args=(repo, note_path, token, cache_path, source, lock_file),
            daemon=True,
        ).start()
        lock_file = None
    except BlockingIOError, OSError, RuntimeError:
        pass
    finally:
        if lock_file is not None:
            lock_file.close()
    return note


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
    except yaml.YAMLError:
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
    parsed = _parse_now_note(_get_now_note() or "")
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
