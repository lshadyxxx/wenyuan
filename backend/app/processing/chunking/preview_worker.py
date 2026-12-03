"""Disposable compute process: only JSON stdin/stdout, no service configuration."""
import json
import sys

from app.processing.chunking.config import ChunkConfig
from app.processing.chunking.core import chunk_document


def main():
    payload = json.load(sys.stdin)
    result = chunk_document(payload["text"], ChunkConfig.model_validate(payload["config"]))
    sys.stdout.write(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
