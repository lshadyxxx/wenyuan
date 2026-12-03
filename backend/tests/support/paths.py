"""Stable repository paths regardless of the test category or working directory."""
from pathlib import Path


TESTS_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = TESTS_ROOT.parent
PROJECT_ROOT = BACKEND_ROOT.parent
APP_ROOT = BACKEND_ROOT / 'app'
PARSER_FIXTURES = TESTS_ROOT / 'fixtures/parser_alignment'
