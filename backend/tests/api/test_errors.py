from fastapi.testclient import TestClient
from app.main import create_app
from app.core.config import Settings


def test_handler_annotations_resolve_when_each_function_is_defined():
    """Exercise eager annotation lookup used by the deployed Python 3.13."""
    import ast
    import inspect
    from app.api import exception_handlers
    from pathlib import Path

    path = Path(exception_handlers.__file__)
    namespace = {'__name__': exception_handlers.__name__}
    for statement in ast.parse(path.read_text(encoding='utf-8')).body:
        exec(compile(ast.Module(body=[statement], type_ignores=[]), str(path), 'exec'), namespace)
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inspect.get_annotations(namespace[statement.name], eval_str=True)


def test_unexpected_database_error_returns_stable_safe_response(tmp_path, monkeypatch) -> None:
    database_path = tmp_path / "unmigrated.sqlite3"
    settings = Settings(_env_file=None,
        database_url=f"sqlite+aiosqlite:///{database_path.as_posix()}",
        redis_url="redis://127.0.0.1:1/0",
        outbox_dispatch_enabled=False,
    )

    from sqlalchemy import create_engine
    from app.db.base import Base
    engine = create_engine(settings.database_url.replace('+aiosqlite', '+pysqlite'))
    Base.metadata.create_all(engine)
    engine.dispose()
    from app.modules.knowledge_bases import service
    async def broken(*args, **kwargs):
        raise RuntimeError('sqlite unmigrated secret')
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        from support.accounts import login_admin
        login_admin(client)
        monkeypatch.setattr(service, 'list_knowledge_bases', broken)
        response = client.get("/api/v1/knowledge-bases")

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "internal_error"
    assert body["request_id"]
    assert response.headers["X-Request-ID"] == body["request_id"]
    assert body["details"] == {}
    assert "sqlite" not in response.text.lower()
    assert "unmigrated" not in response.text.lower()
