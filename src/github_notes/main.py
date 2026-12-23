"""Fetch and cache Markdown notes from GitHub."""

import fcntl
import json
import logging
import os
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from threading import Thread
from typing import BinaryIO, cast
from urllib.parse import quote

_CACHE_TTL = 3600
_logger = logging.getLogger(__name__)


def _read_cache(
    cache_path: Path, source: dict[str, str]
) -> tuple[str | None, float | None, float | None]:
    try:
        decoded = cast(
            object, json.loads(cache_path.read_text(encoding="utf-8"))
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


def _write_cache(cache_path: Path, record: dict[str, object]) -> None:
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


def _refresh(
    repo: str,
    note_path: str,
    token: str,
    cache_path: Path,
    source: dict[str, str],
    lock_file: BinaryIO,
    is_valid: Callable[[str], bool] | None,
) -> None:
    try:
        note, fetched_at, retry_at = _read_cache(cache_path, source)
        now = datetime.now(UTC).timestamp()
        if (
            note is not None
            and fetched_at is not None
            and now - fetched_at < _CACHE_TTL
        ) or (retry_at is not None and now < retry_at):
            return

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
                if response.status != 200:
                    _logger.warning(
                        "GitHub note request failed (HTTP %s).", response.status
                    )
                    raise OSError("GitHub note request failed")
                body = response.read(256 * 1024 + 1)
                if len(body) > 256 * 1024:
                    raise OSError("GitHub note request failed")
                refreshed_note = body.decode("utf-8")
                if is_valid is not None and not is_valid(refreshed_note):
                    _logger.warning("Downloaded GitHub note failed validation.")
                    raise ValueError("Downloaded GitHub note failed validation")
            finally:
                conn.close()
        except OSError, UnicodeError, ValueError, HTTPException:
            record: dict[str, object] = {
                "source": source,
                "note": note,
                "fetched_at": fetched_at,
                "retry_at": datetime.now(UTC).timestamp() + _CACHE_TTL,
            }
        else:
            record = {
                "source": source,
                "note": refreshed_note,
                "fetched_at": datetime.now(UTC).timestamp(),
                "retry_at": 0,
            }
        _write_cache(cache_path, record)
    finally:
        lock_file.close()


def get_cached_note(
    *,
    repo: str,
    note_path: str,
    token: str | None,
    cache_path: Path,
    is_valid: Callable[[str], bool] | None = None,
) -> str | None:
    """Return cached Markdown immediately and refresh it in the background."""
    source = {"repo": repo, "path": note_path}
    note, fetched_at, retry_at = _read_cache(cache_path, source)
    now = datetime.now(UTC).timestamp()
    refresh_due = (
        note is None or fetched_at is None or now - fetched_at >= _CACHE_TTL
    ) and (retry_at is None or now >= retry_at)
    if token is None or not token or not refresh_due:
        return note

    owner, separator, repository = repo.partition("/")
    if not separator or not owner or not repository:
        return note

    lock_file: BinaryIO | None = None
    try:
        lock_file = cache_path.with_suffix(".lock").open("a+b")
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        Thread(
            target=_refresh,
            args=(
                repo,
                note_path,
                token,
                cache_path,
                source,
                lock_file,
                is_valid,
            ),
            daemon=True,
        ).start()
        lock_file = None
    except BlockingIOError, OSError, RuntimeError:
        pass
    finally:
        if lock_file is not None:
            lock_file.close()
    return note
