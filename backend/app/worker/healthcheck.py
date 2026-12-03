"""Probe this container without importing the application/task graph.

CLI/task imports previously consumed Docker's entire five-second budget.
A different replica's reply must never hide this worker's failure.
"""
import os
import socket
import sys

from celery import Celery


def worker_responds(broker_url: str, destination: str) -> bool:
    try:
        with Celery('worker-health', broker=broker_url) as app:
            app.conf.update(
                broker_connection_timeout=2,
                broker_connection_retry=False,
                broker_transport_options={'socket_connect_timeout': 2, 'socket_timeout': 2},
            )
            replies = app.control.ping(destination=[destination], timeout=2, limit=1)
        return any(isinstance(reply, dict) and reply.get(destination) == {'ok': 'pong'} for reply in replies or [])
    except Exception:
        # URLs and exception messages may contain credentials.
        return False


def main() -> int:
    broker = os.environ.get('REDIS_URL')
    destination = os.environ.get('CELERY_WORKER_NODENAME') or f'celery@{socket.gethostname()}'
    healthy = bool(broker) and worker_responds(broker, destination)
    print('worker responded' if healthy else 'worker unavailable')
    return 0 if healthy else 1


if __name__ == '__main__':
    sys.exit(main())