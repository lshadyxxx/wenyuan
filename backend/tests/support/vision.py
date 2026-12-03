"""Local fake vision endpoint, reachable by the real killable parser child."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from threading import Thread

from PIL import Image


def image_bytes(format='png'):
    stream = BytesIO()
    Image.new('RGB', (32, 32), 'white').save(stream, 'PNG' if format == 'png' else 'JPEG')
    return stream.getvalue()


class FakeVision:
    def __init__(self, text='设备编号 EQ-2026-001\n检查合格', status=200):
        self.text, self.status = text, status
        self.requests = []

    def body(self):
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': self.text}}]}


@contextmanager
def vision_server(text='设备编号 EQ-2026-001\n检查合格', status=200):
    provider = FakeVision(text, status)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            provider.requests.append({'path': self.path, 'payload': payload})
            body = json.dumps(provider.body(), ensure_ascii=False).encode('utf-8')
            self.send_response(provider.status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    provider.base_url = f'http://127.0.0.1:{server.server_port}/v1'
    try:
        yield provider
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
