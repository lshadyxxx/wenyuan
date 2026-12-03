"""Expose the shared support package; no test file imports another test file."""
from pathlib import Path
import sys

TESTS_ROOT = Path(__file__).resolve().parent
if str(TESTS_ROOT) not in sys.path:
    sys.path.insert(0, str(TESTS_ROOT))


import pytest


@pytest.fixture(autouse=True)
def bootstrap_test_credentials(monkeypatch):
    # Set explicit deployment credentials only in tests; each fixture owns its DB.
    monkeypatch.setenv('AUTH_BOOTSTRAP_USERNAME', 'testadmin')
    monkeypatch.setenv('AUTH_BOOTSTRAP_PASSWORD', 'test-initial-password-only')
