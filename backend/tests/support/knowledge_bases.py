from collections.abc import Iterator
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from app.db.base import Base
from app.main import create_app
from app.core.config import Settings


@pytest.fixture
def client(tmp_path) -> Iterator[TestClient]:
    database_path = tmp_path / "knowledge-bases.sqlite3"
    settings = Settings(_env_file=None,
        database_url=f"sqlite+aiosqlite:///{database_path.as_posix()}",
        redis_url="redis://127.0.0.1:1/0",
        outbox_dispatch_enabled=False,
    )
    application = create_app(settings)
    schema_engine = create_engine(f"sqlite+pysqlite:///{database_path.as_posix()}")
    Base.metadata.create_all(schema_engine)
    schema_engine.dispose()

    with TestClient(application) as test_client:
        from support.accounts import login_admin
        login_admin(test_client)
        yield test_client
