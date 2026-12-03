from app.core.config import Settings
from app.processing.formats.registry import FORMATS, combination

def test_scope_has_exactly_35_non_audio_extensions_and_verified_default_routes():
    extensions = {ext for item in FORMATS for ext in item.extensions}
    assert extensions == {'.'+ext for ext in "pdf docx xlsx pptx txt csv json md markdown html htm png jpg jpeg xml yaml yml log gif bmp tiff webp doc xls ppt docm xlsm pptm odt ods odp rtf epub mhtml xmind".split()}
    assert len(extensions) == 35
    from app.processing.formats.probes import PROBES
    for item in FORMATS:
        assert item.format in PROBES
        state = combination(item.format, item.default_engine, Settings(_env_file=None))
        assert state.declared and state.verified
        assert state.available or state.reason


def test_office_availability_is_per_format_not_last_loop_value(monkeypatch):
    import app.processing.engines.builtin as builtin
    seen = []
    def availability(fmt, settings):
        seen.append(fmt)
        return 'blocked ' + fmt if fmt in {'doc', 'ppt', 'rtf'} else None
    monkeypatch.setattr(builtin, 'office_availability', availability)
    settings = Settings(_env_file=None)
    for fmt in builtin.OFFICE_HANDLERS:
        state = combination(fmt, 'builtin', settings)
        assert state.verified
        assert state.available == (fmt not in {'doc', 'ppt', 'rtf'})
    assert seen == list(builtin.OFFICE_HANDLERS)
