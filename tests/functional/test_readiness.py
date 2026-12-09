from collections.abc import Generator
from pathlib import Path

import pytest
from flask.testing import FlaskClient
from sqlalchemy import func, select

from app import create_app
from app.database import db
from app.database.models import Request


@pytest.fixture
def readiness_client(tmp_path: Path) -> Generator[FlaskClient]:
    test_config: dict[str, object] = {
        "SECRET_KEY": "readiness-test-secret",
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'default.db'}",
        "SQLALCHEMY_BINDS": {
            "auth": f"sqlite:///{tmp_path / 'auth.db'}",
            "blog": f"sqlite:///{tmp_path / 'blog.db'}",
        },
    }
    app = create_app(test_config, mode="testing", instance_path=str(tmp_path))
    try:
        yield app.test_client()
    finally:
        with app.app_context():
            db.session.remove()
            for engine in db.engines.values():
                engine.dispose()


def test_readyz_returns_ready_without_recording_statistics(
    readiness_client: FlaskClient,
) -> None:
    response = readiness_client.get("/readyz")

    assert response.status_code == 200
    assert response.is_json
    assert response.get_json() == {"status": "ready"}
    assert response.cache_control.no_store

    with readiness_client.application.app_context():
        assert db.session.scalar(select(func.count()).select_from(Request)) == 0


@pytest.mark.parametrize("database", ["default.db", "auth.db", "blog.db"])
def test_readyz_does_not_create_missing_database(
    readiness_client: FlaskClient,
    tmp_path: Path,
    database: str,
) -> None:
    database_path = tmp_path / database
    database_path.unlink()

    response = readiness_client.get("/readyz")

    assert response.status_code == 503
    assert response.get_json() == {"status": "unavailable"}
    assert response.cache_control.no_store
    assert not database_path.exists()


def test_readyz_fails_when_expected_table_is_missing(
    readiness_client: FlaskClient,
) -> None:
    with (
        readiness_client.application.app_context(),
        db.engines["auth"].begin() as connection,
    ):
        _ = connection.exec_driver_sql("DROP TABLE user")

    response = readiness_client.get("/readyz")

    assert response.status_code == 503
    assert response.get_json() == {"status": "unavailable"}
