from pathlib import Path

import pytest
from flask.testing import FlaskClient
from sqlalchemy import func, select

from app.database import db
from app.database.models import Request


def test_readyz_returns_ready_without_recording_statistics(
    file_db_client: FlaskClient,
) -> None:
    response = file_db_client.get("/readyz")

    assert response.status_code == 200
    assert response.is_json
    assert response.get_json() == {"status": "ready"}
    assert response.cache_control.no_store

    with file_db_client.application.app_context():
        assert db.session.scalar(select(func.count()).select_from(Request)) == 0


@pytest.mark.parametrize("database", ["default.db", "auth.db", "blog.db"])
def test_readyz_does_not_create_missing_database(
    file_db_client: FlaskClient,
    tmp_path: Path,
    database: str,
) -> None:
    database_path = tmp_path / database
    database_path.unlink()

    response = file_db_client.get("/readyz")

    assert response.status_code == 503
    assert response.get_json() == {"status": "unavailable"}
    assert response.cache_control.no_store
    assert not database_path.exists()


def test_readyz_fails_when_expected_table_is_missing(
    file_db_client: FlaskClient,
) -> None:
    with (
        file_db_client.application.app_context(),
        db.engines["auth"].begin() as connection,
    ):
        _ = connection.exec_driver_sql("DROP TABLE user")

    response = file_db_client.get("/readyz")

    assert response.status_code == 503
    assert response.get_json() == {"status": "unavailable"}
