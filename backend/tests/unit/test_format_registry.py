from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import ApiError
from app.modules.documents.contracts import UploadManifest
from app.modules.documents.service import fingerprint
from app.modules.documents.validation import resolve_parsers
from app.processing.formats import (BY_FORMAT, FORMATS, combination, format_for_filename, register_verified)
from app.processing.formats import registry


def configured():
    return Settings(_env_file=None, mineru_base_url="https://mineru.example/api/v4", mineru_api_key="test",
        vision_model_base_url="https://vision.example/v1", vision_model_name="test", vision_model_api_key="test")


def test_q24_declarations_and_adr0033_defaults_are_complete():
    expected = {
        "pdf": ("mineru_cloud", {"builtin", "markitdown", "mineru_cloud"}),
        "docx": ("builtin", {"builtin", "markitdown", "mineru_cloud"}),
        "xlsx": ("builtin", {"builtin", "markitdown"}),
        "pptx": ("markitdown", {"builtin", "markitdown", "mineru_cloud"}),
        "txt": ("lightweight", {"lightweight"}),
        "csv": ("lightweight", {"lightweight", "markitdown"}),
        "json": ("lightweight", {"lightweight"}),
        "markdown": ("lightweight", {"lightweight", "builtin", "markitdown"}),
        "html": ("builtin", {"builtin"}),
        "png": ("mineru_cloud", {"lightweight", "builtin", "mineru_cloud"}),
        "jpg": ("mineru_cloud", {"lightweight", "builtin", "mineru_cloud"}),
    }
    assert {item.format: (item.default_engine, set(item.engines)) for item in FORMATS if item.format in expected} == expected
    for format, (_, engines) in expected.items():
        for engine in registry.ENGINE_IDS:
            state = combination(format, engine, configured())
            assert state.declared == (engine in engines)
            assert state.verified == state.available == ((format in {"pdf", "png", "jpg"} and engine == "mineru_cloud")
                or (format in {"docx", "html", "markdown", "xlsx", "pdf", "png", "jpg"} and engine == "builtin")
                or (engine == "markitdown" and engine in engines)
                or (format in {"txt", "markdown", "csv", "json", "png", "jpg"} and engine == "lightweight"))
            assert (state.reason is None) == state.available
            if format in {"docx", "pptx"} and engine == "mineru_cloud":
                assert state.declared and not state.verified and not state.available
                assert "来源覆盖验收未通过" in state.reason
    for name, format in [("A.HTM", "html"), ("B.jpeg", "jpg"), ("C.markdown", "markdown"), ("D.md", "markdown")]:
        assert format_for_filename(name).format == format
    assert format_for_filename("legacy.doc").format == "doc"
    assert format_for_filename("unsupported.mp3") is None
    assert max(len(item.media_type) for item in FORMATS) > 64


def test_engine_can_register_only_declared_verified_formats(monkeypatch):
    monkeypatch.setattr(registry, "_verified", dict(registry._verified))
    monkeypatch.setattr(registry, "_checks", dict(registry._checks))
    with pytest.raises(ValueError):
        register_verified("lightweight", ["pdf"], availability=lambda settings: None)
    register_verified("lightweight", ["txt"], availability=lambda settings: None)
    assert combination("txt", "lightweight", configured()).available
    assert not combination("csv", "lightweight", configured()).available
    register_verified("builtin", ["xlsx"], availability=lambda settings: "dependency missing")
    state = combination("xlsx", "builtin", configured())
    assert state.verified and not state.available and state.reason == "dependency missing"


def test_manifest_mode_depends_on_effective_batch_routes(monkeypatch):
    manifest = UploadManifest(batch_id=uuid4())
    assert manifest.mineru_mode is None and manifest.parser_overrides == {}
    with pytest.raises(ApiError) as error:
        resolve_parsers(["pdf"], manifest, {}, configured())
    assert error.value.code == "mineru_mode_required"
    monkeypatch.setattr(registry, "_verified", dict(registry._verified))
    monkeypatch.setattr(registry, "_checks", dict(registry._checks))
    register_verified("lightweight", ["txt"], availability=lambda settings: None)
    route = resolve_parsers(["txt"], manifest, {}, configured())["txt"]
    assert route["options"] == {} and route["engine"] == "lightweight"
    with pytest.raises(ApiError) as error:
        resolve_parsers(["txt", "pdf"], manifest, {}, configured())
    assert error.value.code == "mineru_mode_required"
    for overrides in [{"unknown": "builtin"}, {"pdf": "vlm"}, {"pdf": "unknown"}]:
        with pytest.raises(ValidationError):
            UploadManifest(batch_id=uuid4(), parser_overrides=overrides)


def test_route_precedence_sources_and_options_affect_fingerprint(monkeypatch):
    monkeypatch.setattr(registry, "_verified", dict(registry._verified))
    monkeypatch.setattr(registry, "_checks", dict(registry._checks))
    register_verified("builtin", ["pdf"], availability=lambda settings: None)
    manifest = UploadManifest(batch_id=uuid4(), mineru_mode="vlm")
    system = resolve_parsers(["pdf"], manifest, {}, configured())["pdf"]
    kb = resolve_parsers(["pdf"], manifest, {"parser_overrides": {"pdf": "builtin"}}, configured())["pdf"]
    manifest.parser_overrides = {"pdf": "mineru_cloud"}
    upload = resolve_parsers(["pdf"], manifest, {"parser_overrides": {"pdf": "builtin"}}, configured())["pdf"]
    assert system["sources"]["engine"] == "system_default"
    assert kb["engine"] == "builtin" and kb["sources"]["engine"] == "knowledge_base_default"
    assert upload["engine"] == "mineru_cloud" and upload["sources"]["engine"] == "upload_override"
    manifest.mineru_mode = "pipeline"
    pipeline = resolve_parsers(["pdf"], manifest, {}, configured())["pdf"]
    assert len({fingerprint(item) for item in (system, kb, upload, pipeline)}) == 4


@pytest.mark.parametrize("engine,format", [("builtin","png"),("builtin","jpg"),
    ("lightweight","png"),("lightweight","jpg"),("builtin","pdf")])
@pytest.mark.parametrize("missing", ["vision_model_base_url","vision_model_name","vision_model_api_key"])
def test_vision_config_gates_only_vision_formats(engine, format, missing):
    settings = configured()
    assert combination(format, engine, settings).available
    setattr(settings, missing, "")
    state = combination(format, engine, settings)
    assert state.verified and not state.available and missing in state.reason
    for text_format, text_engine in [("txt","lightweight"),("docx","builtin"),("xlsx","builtin")]:
        assert combination(text_format, text_engine, settings).available
    assert not combination("pptx","builtin",settings).verified


def test_format_availability_map_must_cover_registered_formats():
    with pytest.raises(ValueError, match="every verified format"):
        register_verified("builtin", ["pdf","png"], availability={"pdf": lambda settings: None})
