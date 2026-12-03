"""Internal subprocess entry point: no text extraction, OCR or external calls."""
import json
import sys

from pypdf import PdfReader


def main():
    try:
        if sys.platform != "win32":
            import resource
            resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
        with open(sys.argv[1], "rb") as source:
            if not source.read(8).startswith(b"%PDF-"):
                return 1
            source.seek(0)
            reader = PdfReader(source, strict=True)
            if reader.is_encrypted:
                return 1
            pages = len(reader.pages)
            if pages < 1:
                return 1
            print(json.dumps({"pages": pages}))
            return 0
    except Exception:
        return 1


if __name__ == "__main__":
    sys.exit(main())
