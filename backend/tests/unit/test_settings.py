from support.paths import PROJECT_ROOT
from app.core.config import PROJECT_ENV_FILE, Settings


def test_default_env_is_project_root_and_ignores_working_directory(tmp_path, monkeypatch):
    assert PROJECT_ENV_FILE == PROJECT_ROOT / ".env"
    monkeypatch.delenv("MINERU_BASE_URL", raising=False)
    initial = Settings()
    (tmp_path / ".env").write_text("MINERU_BASE_URL=https://wrong.invalid/api/v4", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    actual = Settings()
    assert actual.mineru_base_url == initial.mineru_base_url
    assert actual.mineru_base_url != "https://wrong.invalid/api/v4"


def test_process_environment_overrides_env_file(tmp_path, monkeypatch):
    config = tmp_path / "settings.env"
    config.write_text("MINERU_BASE_URL=https://file.invalid/api/v4", encoding="utf-8")
    monkeypatch.setenv("MINERU_BASE_URL", "https://process.invalid/api/v4")
    assert Settings(_env_file=config).mineru_base_url == "https://process.invalid/api/v4"
