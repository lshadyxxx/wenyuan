from unittest.mock import MagicMock, patch

import pytest

from app.worker.healthcheck import main, worker_responds


@pytest.mark.parametrize('replies, expected', [
    ([{'celery@local': {'ok': 'pong'}}], True),
    ([], False), (None, False),
    ([{'celery@other': {'ok': 'pong'}}], False),
    ([{'celery@local': {'error': 'failed'}}], False),
    ([None, 'pong'], False),
])
def test_only_target_worker_pong_is_healthy(replies, expected):
    app = MagicMock()
    app.control.ping.return_value = replies
    with patch('app.worker.healthcheck.Celery') as factory:
        factory.return_value.__enter__.return_value = app
        assert worker_responds('redis://127.0.0.1:6379/0', 'celery@local') is expected
    app.control.ping.assert_called_once_with(destination=['celery@local'], timeout=2, limit=1)


def test_broker_exception_fails_without_printing_secret(capsys, monkeypatch):
    monkeypatch.setenv('REDIS_URL', 'redis://:secret@127.0.0.1:1/0')
    with patch('app.worker.healthcheck.Celery', side_effect=RuntimeError('secret')):
        assert main() == 1
    assert capsys.readouterr().out == 'worker unavailable\n'


def test_missing_broker_fails(monkeypatch):
    monkeypatch.delenv('REDIS_URL', raising=False)
    with patch('app.worker.healthcheck.worker_responds') as probe:
        assert main() == 1
        probe.assert_not_called()


def test_default_and_explicit_node_name(monkeypatch):
    monkeypatch.setenv('REDIS_URL', 'redis://127.0.0.1:6379/0')
    monkeypatch.delenv('CELERY_WORKER_NODENAME', raising=False)
    with patch('app.worker.healthcheck.socket.gethostname', return_value='local'), patch('app.worker.healthcheck.worker_responds', return_value=True) as probe:
        assert main() == 0
        probe.assert_called_once_with('redis://127.0.0.1:6379/0', 'celery@local')
    monkeypatch.setenv('CELERY_WORKER_NODENAME', 'custom@local')
    with patch('app.worker.healthcheck.worker_responds', return_value=True) as probe:
        assert main() == 0
        probe.assert_called_once_with('redis://127.0.0.1:6379/0', 'custom@local')