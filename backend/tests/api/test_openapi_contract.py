from support.paths import BACKEND_ROOT
from fastapi.testclient import TestClient
import runpy
from app.main import create_app
from app.core.config import Settings


def test_openapi_describes_knowledge_base_crud_and_stable_errors() -> None:
    settings = Settings(_env_file=None,
        database_url="sqlite+aiosqlite:///:memory:",
        redis_url="redis://127.0.0.1:1/0",
        outbox_dispatch_enabled=False,
    )

    schema = create_app(settings).openapi()

    paths = schema["paths"]
    assert "/api/v1/knowledge-bases" in paths
    assert set(paths["/api/v1/knowledge-bases"]) == {"get", "post"}
    assert paths["/api/v1/knowledge-bases"]["post"]["responses"]["409"]
    for status in ("404", "409", "422", "500"):
        error_schema = paths["/api/v1/knowledge-bases"]["post"]["responses"][status]["content"]["application/json"]["schema"]
        assert error_schema["$ref"].endswith("/ErrorResponse")
    assert "/api/v1/knowledge-bases/{knowledge_base_id}" in paths
    assert "/api/v1/health/live" in paths
    assert "/api/v1/health/ready" in paths


def test_exported_contract_and_frontend_types_match_backend() -> None:
    script = BACKEND_ROOT / "scripts/export_contract.py"
    exporter = runpy.run_path(str(script))
    for path, expected in exporter["render_contract"]().items():
        assert path.read_text(encoding="utf-8") == expected, f"Regenerate API contract: {path}"
