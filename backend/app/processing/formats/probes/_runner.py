"""Internal probe process: no extraction, network calls or external resources."""
import importlib
import json
import sys

from ._checks import ProbeRejected

FORMATS = {"docx", "xlsx", "pptx", "png", "jpg", "txt", "markdown", "csv", "json", "html"}

GROUP_PROBES = {
    **dict.fromkeys(('xml', 'yaml', 'log'), 'structured_text'),
    **dict.fromkeys(('gif', 'bmp', 'tiff', 'webp'), 'extended_images'),
    **dict.fromkeys(('doc', 'xls', 'ppt', 'docm', 'xlsm', 'pptm', 'odt', 'ods', 'odp', 'rtf'), 'extended_office'),
    **dict.fromkeys(('epub', 'mhtml', 'xmind'), 'archives'),
}


def main():
    try:
        if sys.platform != "win32":
            import resource
            resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
        format, limits, path = sys.argv[1:]
        if format not in FORMATS and format not in GROUP_PROBES:
            raise ValueError("Unknown probe")
        probe = importlib.import_module(f".{GROUP_PROBES.get(format, format)}", __package__)
        if format in GROUP_PROBES:
            probe.inspect(path, json.loads(limits), format)
        else:
            probe.inspect(path, json.loads(limits))
        print(json.dumps({"ok": True}))
        return 0
    except ProbeRejected as error:
        print(json.dumps({"error": error.code}))
    except Exception:
        # Do not leak parser internals, file content or filesystem paths.
        print(json.dumps({"error": "invalid_file"}))
    return 1


if __name__ == "__main__":
    sys.exit(main())
