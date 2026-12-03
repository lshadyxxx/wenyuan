"""Explicit local observations, never a database/network hook or an inferred zero.

A coordinator writes capabilities.json and <run_id>.json into a dedicated directory.
Every receipt is retained JSON bytes plus SHA256, not a normalized assertion alone.
See observations.schema.json and README.md for the local (non-public) protocol.
"""
from __future__ import annotations
import base64
import json
from pathlib import Path
from uuid import UUID
from common import ContractBlocked, canonical_bytes, check_hash, digest, read_json, require, validate_no_credentials

PROFILE = 'ac-c-observations-v1'
KINDS = ('model_boundary', 'retrieval', 'database', 'source_context', 'semantic_review', 'artifacts')


def blob_bytes(blob):
    require(isinstance(blob, dict) and check_hash(blob.get('sha256')), 'receipt SHA256 required')
    try:
        data = base64.b64decode(blob.get('body_base64', ''), validate=True)
    except (ValueError, TypeError) as error:
        raise ContractBlocked('invalid receipt bytes') from error
    require(data and digest(data) == blob['sha256'], 'receipt bytes/hash mismatch')
    return data


def json_receipt(blob):
    data = blob_bytes(blob)
    def unique(pairs):
        value = {}
        for key, item in pairs:
            require(key not in value, 'duplicate receipt JSON key')
            value[key] = item
        return value
    result = json.loads(data, object_pairs_hook=unique)
    require(isinstance(result, dict), 'receipt must be a JSON object')
    validate_no_credentials(result)
    return result


class DirectoryObservations:
    def __init__(self, directory=None):
        self.directory = Path(directory).resolve() if directory else None

    def preflight(self, runtime):
        if self.directory is None or not (self.directory/'capabilities.json').is_file():
            raise ContractBlocked('observations directory/capabilities.json missing; model/DB/retrieval unknown')
        value = read_json(self.directory/'capabilities.json')
        validate_no_credentials(value)
        require(value.get('schema_version') == 1 and value.get('profile') == PROFILE, 'unknown observations profile')
        require(value.get('provenance') == 'live_observation', 'synthetic observation capability cannot authorize HTTP')
        require(value.get('coordinator_message_id') == runtime.get('coordinator_message_id'), 'observations authorization mismatch')
        require(value.get('integration_commit') == runtime.get('integration_commit'), 'observations runtime commit mismatch')
        require(value.get('namespaces') == runtime.get('namespaces'), 'observations namespace mismatch')
        if not set(KINDS) <= set(value.get('hooks', [])):
            raise ContractBlocked('observations hook coverage incomplete: '+', '.join(sorted(set(KINDS)-set(value.get('hooks', [])))))
        return value

    def load(self, run_id):
        require(str(UUID(run_id)) == run_id, 'invalid observation run ID')
        if self.directory is None:
            raise ContractBlocked('no observations directory; model/DB/retrieval counts unknown')
        path = self.directory/(run_id+'.json')
        if not path.is_file():
            raise ContractBlocked('run observations not yet retained: '+run_id)
        data = path.read_bytes()
        require(len(data) <= 64*1024*1024, 'observations byte budget exceeded')
        value = json.loads(data)
        validate_no_credentials(value)
        require(value.get('profile') == PROFILE and value.get('schema_version') == 1 and value.get('run_id') == run_id, 'run observations identity/profile mismatch')
        return value


def scoped(blob, kind, *, run_id, session_id, runtime, provenance):
    value = json_receipt(blob)
    require(value.get('schema_version') == 1 and value.get('kind') == kind, 'unknown '+kind+' receipt schema')
    require(value.get('run_id') == run_id and value.get('session_id') == session_id, kind+' receipt run/session mismatch')
    require(value.get('integration_commit') == runtime.get('integration_commit'), kind+' receipt commit mismatch')
    require(value.get('namespaces') == runtime.get('namespaces'), kind+' receipt namespace mismatch')
    require(value.get('coordinator_message_id') == runtime.get('coordinator_message_id'), kind+' receipt authority mismatch')
    require(value.get('provenance') == provenance, kind+' receipt provenance mismatch')
    require(isinstance(value.get('observed_at'), str) and value['observed_at'], kind+' receipt observation time missing')
    return value


def model_capture(observations, *, run_id, session_id, runtime, live):
    receipts = observations.get('model_receipts')
    if not isinstance(receipts, list) or not receipts:
        raise ContractBlocked('model invocation receipts missing; actual call count unknown, not zero')
    require(len(receipts) <= 1, 'per-case main model call budget exceeded; no implicit retries')
    captures, ids = [], set()
    for blob in receipts:
        value = scoped(blob, 'model_invocation', run_id=run_id, session_id=session_id, runtime=runtime,
                       provenance='live_model_boundary' if live else 'synthetic_model_boundary')
        require(value.get('invocation_id') and value['invocation_id'] not in ids, 'missing/duplicate invocation identity')
        ids.add(value['invocation_id'])
        require(value.get('model') == runtime.get('model'), 'actual model identity differs from runtime')
        require(value.get('captured_before_model_call') is True and value.get('capture_phase') == 'before_invoke', 'model receipt was not captured before invoke')
        require(value.get('invoked') is True, 'planned invocation cannot count as actual model call')
        messages = value.get('messages')
        require(isinstance(messages, list) and messages and all(isinstance(m, dict) and set(m) == {'role', 'content'} and
            m['role'] in ('system', 'user', 'assistant') and isinstance(m['content'], str) for m in messages), 'model boundary requires ordered exact role/content strings')
        logical = canonical_bytes(messages)
        require(value.get('logical_messages_sha256') == digest(logical), 'model canonical UTF8 message hash mismatch')
        require(base64.b64decode(value.get('logical_messages_bytes_base64', ''), validate=True) == logical, 'model canonical message bytes mismatch')
        capture = dict(kind='live_model_boundary' if live else 'synthetic_checker', messages=messages,
            messages_sha256=digest(logical), logical_messages_sha256=digest(logical),
            logical_messages_bytes_base64=value['logical_messages_bytes_base64'], captured_before_model_call=True,
            invocation_id=value['invocation_id'], receipt_sha256=blob['sha256'])
        for key in ('request_body_base64', 'request_body_sha256'):
            if key in value:
                capture[key] = value[key]
        captures.append(capture)
    # The local envelope bytes are independently hashed and retained with every receipt.
    return captures[0], len(receipts), digest(canonical_bytes(receipts))
