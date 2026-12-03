"""Importable test-only engine for the real killable parser subprocess.

A pytest importlib-only tests.api module cannot be unpickled in a fresh Python
process, especially when another installed package owns the name tests.
"""
from app.integrations.models.vision import VisionClient
from app.processing.engines import LocalParserEngine
from app.processing.engines.builtin.extended_images import FORMAT_HANDLERS, parse


class FixtureEngine(LocalParserEngine):
    name = 'builtin'
    handlers = FORMAT_HANDLERS

    def parse(self, source):
        return parse(source, self.settings, client=VisionClient(self.settings))
