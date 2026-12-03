"""Offline-only AC-P utilities. Importing this package performs no network I/O."""
from __future__ import annotations
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
PREPARATION = ROOT / 'docs/implementation/chat-upload-35/evidence/AC/preparation'
F6 = ROOT / 'backend/scripts/acceptance/chat_upload35_parsing/expected.json'
F6_HASH = '9803f54cf1305c258f141a5b811dbc4123a9a0992f92d8440054b98a988a0fad'
EXACT35 = frozenset('bmp csv doc docm docx epub gif htm html jpeg jpg json log markdown md mhtml odp ods odt pdf png ppt pptm pptx rtf tiff txt webp xls xlsm xlsx xmind xml yaml yml'.split())
TERMINAL = frozenset(('succeeded', 'failed', 'cancelled', 'interrupted'))

class InvalidEvidence(ValueError):
    pass

class ContractBlocked(InvalidEvidence):
    pass

def require(condition, message):
    if not condition:
        raise InvalidEvidence(message)

def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def canonical_bytes(value):
    """AC canonical JSON hash, explicitly NOT the provider's transport bytes."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')

def utc_now():
    return datetime.now(timezone.utc).isoformat()

def check_hash(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None

def pinned_path(relative):
    path = (ROOT / relative).resolve()
    require(path.is_relative_to(ROOT.resolve()), 'fixture path escapes this worktree')
    require(path.is_file(), 'missing fixture: ' + str(relative))
    return path

def safe_resource(name):
    require(isinstance(name, str) and name and len(name) <= 500, 'invalid resource name')
    require(not any(c in name for c in (chr(92), ':', '%', '?', '#')), 'unsafe resource name')
    require(all(part not in ('', '.', '..') for part in name.split('/')), 'unsafe resource path')
    return name

def validate_no_credentials(value):
    """Refuse credential-shaped fields before any durable evidence write."""
    if isinstance(value, dict):
        for key, item in value.items():
            lowered = key.lower().replace('-', '_')
            require(lowered not in {'authorization','cookie','set_cookie','api_key','password','secret','access_token','refresh_token'}, 'credential field rejected: ' + key)
            validate_no_credentials(item)
    elif isinstance(value, list):
        for item in value:
            validate_no_credentials(item)
    elif isinstance(value, str):
        require(re.search('(?i)bearer[ ]+[a-z0-9._-]{8,}', value) is None, 'credential value rejected')
        require(re.search('sk-[A-Za-z0-9_-]{16,}', value) is None, 'API key value rejected')
        if value.startswith(('http://', 'https://')):
            parsed = urlsplit(value)
            require(not parsed.username and not parsed.password, 'credential in URL')
            require(not parsed.query, 'evidence URLs must omit credential-bearing query strings')

def write_new(path, value, *, preparation_only=True):
    """Create once; never replace failed or successful previous evidence."""
    path = Path(path).resolve()
    if preparation_only:
        require(path.is_relative_to(PREPARATION.resolve()), 'AC-P writes only preparation evidence')
    validate_no_credentials(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8', newline='') as stream:
        stream.write(json.dumps(value, ensure_ascii=False, indent=2) + chr(10))

def validate_runtime(runtime, base_url):
    require(runtime.get('schema_version') == 1, 'runtime schema_version required')
    require(runtime.get('acceptance_authorized') is True and runtime.get('coordinator_message_id'), 'new AC execution authorization required')
    require(runtime.get('runtime_ready') is True, 'runtime not ready')
    require(runtime.get('base_url') == base_url, 'runtime base URL mismatch')
    parsed = urlsplit(base_url)
    require(parsed.scheme in ('http', 'https') and parsed.hostname and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment, 'invalid base URL')
    require(runtime.get('expected_sha256') == F6_HASH, 'F6 expectation hash mismatch')
    require(runtime.get('questions_sha256') == digest((HERE/'questions.json').read_bytes()), 'question manifest hash mismatch')
    require(runtime.get('no_model_mocks') is True, 'real main model attestation required')
    integration=runtime.get('integration_commit')
    require(isinstance(integration,str) and re.fullmatch('[0-9a-f]{40}',integration) is not None, 'exact acceptance integration commit required')
    for service in ('api', 'worker', 'frontend'):
        entry = runtime.get('services', {}).get(service, {})
        require(isinstance(entry.get('commit'),str) and re.fullmatch('[0-9a-f]{40}', entry['commit']) is not None, service + ' exact commit required')
        require(entry['commit'] == integration, service + ' differs from approved acceptance commit')
        require(check_hash(entry.get('source_sha256')), service + ' source bytes hash required')
        require(check_hash(entry.get('image_sha256')), service + ' image/artifact hash required')
        require(entry.get('image') and entry.get('observed_at') and entry.get('evidence_path'), service + ' observed build evidence required')
        if service != 'worker':
            require(type(entry.get('port')) is int and 1 <= entry['port'] <= 65535, service + ' port required')
    require(runtime['services']['api']['port'] == (parsed.port or (443 if parsed.scheme == 'https' else 80)), 'API port mismatch')
    namespaces = runtime.get('namespaces', {})
    require(all(isinstance(namespaces.get(key), str) and namespaces[key] for key in ('database','bucket','collection','queue')), 'exact isolated namespaces required')
    require(runtime.get('model', {}).get('name') and runtime.get('model', {}).get('endpoint_host'), 'main model identity required without credentials')
    require(runtime.get('worker_process_identity'), 'worker identity required')
    validate_no_credentials(runtime)
    return runtime
