from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from app.db.base import Base
from app.main import create_app
from app.core.config import Settings


def test_service_status_reports_missing_optional_services_without_hiding_database(
    tmp_path,
) -> None:
    database_path = tmp_path / "service-status.sqlite3"
    settings = Settings(
        _env_file=None, mineru_base_url="", mineru_api_key="",
        database_url=f"sqlite+aiosqlite:///{database_path.as_posix()}",
        redis_url="redis://127.0.0.1:1/0",
        outbox_dispatch_enabled=False,
    )
    application = create_app(settings)
    schema_engine = create_engine(f"sqlite+pysqlite:///{database_path.as_posix()}")
    Base.metadata.create_all(schema_engine)
    schema_engine.dispose()

    with TestClient(application) as client:
        from support.accounts import login_admin
        login_admin(client)
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["components"]["database"]["status"] == "ready"
    assert body["components"]["worker"]["status"] == "unavailable"
    assert body["components"]["parsing"]["status"] == "ready"
    assert body["components"]["parsing"]["engines"]["builtin"]["status"] == "ready"
    assert body["components"]["parsing"]["engines"]["markitdown"]["status"] == "ready"
    assert body["components"]["parsing"]["engines"]["lightweight"]["status"] == "ready"
    assert body["components"]["parsing"]["engines"]["mineru_cloud"]["status"] == "not_configured"
    assert body["components"]["indexing"]["status"] == "not_configured"
    assert body["components"]["qa"]["status"] == "not_configured"


def test_database_without_migration_is_not_reported_ready(tmp_path) -> None:
    settings = Settings(
        _env_file=None, mineru_base_url="", mineru_api_key="",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'empty.sqlite3').as_posix()}",
        redis_url="redis://127.0.0.1:1/0",
        outbox_dispatch_enabled=False,
    )
    import pytest
    from sqlalchemy.exc import OperationalError
    with pytest.raises(OperationalError), TestClient(create_app(settings)):
        pass
