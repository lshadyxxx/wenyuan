"""Export M0 OpenAPI and TypeScript types; fail on unsupported schema constructs."""

import argparse
import hashlib
import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from app.main import create_app  # noqa: E402
from app.modules.qa.planning_contracts import ProposedPlan  # noqa: E402


def ts_type(schema: dict) -> str:
    if not schema:
        return "unknown"
    if "$ref" in schema:
        return f"ApiSchemas[{json.dumps(schema['$ref'].rsplit('/', 1)[1])}]"
    if "enum" in schema:
        return " | ".join(json.dumps(value, ensure_ascii=False) for value in schema["enum"])
    if "const" in schema:
        return json.dumps(schema["const"], ensure_ascii=False)
    if "anyOf" in schema:
        return " | ".join(ts_type(item) for item in schema["anyOf"])
    kind = schema.get("type")
    if kind in {"integer", "number"}:
        return "number"
    if kind == "string" and schema.get("format") == "binary":
        return "Blob"
    if kind in {"string", "boolean", "null"}:
        return kind
    if kind == "array":
        return f"Array<{ts_type(schema['items'])}>"
    if kind == "object":
        required = schema.get("required", [])
        fields = [
            f"{json.dumps(key)}{'' if key in required else '?'}: {ts_type(value)}"
            for key, value in schema.get("properties", {}).items()
        ]
        additional = schema.get("additionalProperties", not fields)
        if additional:
            fields.append(f"[key: string]: {ts_type(additional) if isinstance(additional, dict) else 'unknown'}")
        return "{ " + "; ".join(fields) + " }"
    raise ValueError(f"Unsupported OpenAPI schema: {schema}")


def render_contract() -> dict[Path, str]:
    schema = create_app().openapi()
    document = json.dumps(schema, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    digest = hashlib.sha256(document.encode()).hexdigest()
    lines = [
        "// Generated from contracts/openapi.json. Do not edit by hand.",
        f"// schema-sha256: {digest}",
        "export interface ApiSchemas {",
    ]
    for name, definition in sorted(schema["components"]["schemas"].items()):
        lines.append(f"  {json.dumps(name)}: {ts_type(definition)}")
    lines.extend(["}", "", "export interface ApiPaths {"])
    for path, methods in sorted(schema["paths"].items()):
        lines.append(f"  {json.dumps(path)}: {{")
        for method, operation in sorted(methods.items()):
            lines.append(f"    {json.dumps(method)}: {{")
            contents = operation.get("requestBody", {}).get("content", {})
            body = contents.get("application/json") or contents.get("multipart/form-data")
            if body:
                lines.append(f"      body: {ts_type(body['schema'])}")
            lines.append("      responses: {")
            for status, response in sorted(operation["responses"].items()):
                content = response.get("content", {}).get("application/json", {})
                lines.append(f"        {json.dumps(status)}: {ts_type(content.get('schema', {}))}")
            lines.extend(["      }", "    }"])
        lines.append("  }")
    lines.append("}")
    return {
        ROOT / "contracts/openapi.json": document,
        ROOT / "docs/specs/cross-border-qa-proposed-plan.schema.json": json.dumps(
            ProposedPlan.model_json_schema(), indent=2, ensure_ascii=False, sort_keys=True) + chr(10),
        ROOT / "frontend/src/api/generated.ts": "\n".join(lines) + "\n",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    stale = []
    for path, expected in render_contract().items():
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != expected:
                stale.append(str(path.relative_to(ROOT)))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(expected, encoding="utf-8", newline="\n")
    if stale:
        parser.exit(1, f"Stale API contract: {', '.join(stale)}. Run backend/scripts/export_contract.py.\n")


if __name__ == "__main__":
    main()
