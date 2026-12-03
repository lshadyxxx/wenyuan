"""Read-only local preflight. Inventory completeness is an operator attestation.

This cannot stop an undisclosed old process. Run before starting writers, after
stopping/draining old workers. It deliberately does not advertise full_scope
API compatibility, which belongs to the later consumer/API batches.
"""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

from sqlalchemy import inspect, text

CAPABILITIES = {'capture_contract': 2, 'field_evidence': 1, 'capture_journal': 1,
                'evidence_cleanup': 1, 'set_action_requirements': 1,
                  'sync_socket_deadline': 1, 'writer_launch_gate': 1, 'full_scope_api': 0}
REQUIRED_FILES = ('modules/memory/capture_runtime.py', 'modules/memory/evidence.py',
                  'modules/memory/jobs.py', 'modules/memory/service.py',
                  'integrations/models/memory_transport.py',
                  'integrations/models/memory_sync_network.py')


def build_capabilities(backend):
    root = Path(backend).resolve()
    descriptor = root/'app/modules/memory/compatibility.py'
    if not descriptor.is_file():
        return dict(capabilities={}, verified=False, reason='unknown_writer_build')
    try:
        tree = ast.parse(descriptor.read_text(encoding='utf-8-sig'))
        capabilities = next(ast.literal_eval(node.value) for node in tree.body
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'CAPABILITIES'
                                                   for t in node.targets))
        files = {relative: hashlib.sha256((root/'app'/relative).read_bytes()).hexdigest()
                 for relative in REQUIRED_FILES}
        digest = hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()
        return dict(capabilities=capabilities, verified=True, build_digest=digest)
    except (OSError, ValueError, SyntaxError, StopIteration):
        return dict(capabilities={}, verified=False, reason='incomplete_writer_build')


def check_writers(connection, backends, *, inventory_complete=False, full_scope=False):
    inspector = inspect(connection)
    columns = {table: {c['name'] for c in inspector.get_columns(table)}
               if inspector.has_table(table) else set()
               for table in ('memory_jobs','memory_revision_supports')}
    revisions = (list(connection.scalars(text('SELECT version_num FROM alembic_version')))
                 if inspector.has_table('alembic_version') else [])
    reasons = []
    if not inventory_complete: reasons.append('writer_inventory_unconfirmed')
    if not backends: reasons.append('writer_inventory_empty')
    # A later unrelated migration may legitimately follow the memory revision.
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    backend = Path(__file__).resolve().parents[3]
    config = Config(str(backend/'alembic.ini'))
    config.set_main_option('script_location',str(backend/'migrations'))
    scripts = ScriptDirectory.from_config(config)
    try:
        compatible_schema = len(revisions)==1 and any(
            row.revision=='0023_memory_full_scope_contract'
            for row in scripts.iterate_revisions(revisions[0],'base'))
    except Exception:
        compatible_schema = False
    if (not compatible_schema
            or 'capture_report' not in columns['memory_jobs']
            or 'evidence_map' not in columns['memory_revision_supports']):
        reasons.append('schema_capability_mismatch')
    builds = [build_capabilities(path) for path in backends]
    for build in builds:
        if not build['verified'] or any(build['capabilities'].get(key,0) < value
                for key,value in CAPABILITIES.items() if key != 'full_scope_api'):
            reasons.append('old_or_unknown_writer')
        if full_scope and build['capabilities'].get('full_scope_api',0) < 1:
            reasons.append('full_scope_api_not_ready')
    return dict(status='blocked' if reasons else 'compatible_local_capture',
        reasons=sorted(set(reasons)), schema_heads=revisions, builds=builds,
        inventory_attested=inventory_complete, full_scope=full_scope)


def main():
    import argparse
    import os
    from sqlalchemy import create_engine
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--writers',nargs='+',required=True,help='Backend roots of every API/worker writer')
    parser.add_argument('--database-env',default='DATABASE_URL')
    parser.add_argument('--inventory-complete',action='store_true')
    parser.add_argument('--full-scope',action='store_true')
    parser.add_argument('--exec',dest='launch',nargs=argparse.REMAINDER,
                        help='Optional writer command; launched only after a compatible preflight')
    args=parser.parse_args()
    engine=create_engine(os.environ[args.database_env])
    try:
        with engine.connect() as connection, connection.begin():
            if connection.dialect.name=='postgresql':
                connection.execute(text('SET TRANSACTION READ ONLY'))
            result=check_writers(connection,args.writers,
                inventory_complete=args.inventory_complete,full_scope=args.full_scope)
        print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
    finally:
        engine.dispose()
    if result['status']=='blocked':
        return 2
    if args.launch is not None:
        if not args.launch:
            parser.error('--exec requires a command')
        # No shell interpolation. Close the preflight connection before taking
        # ownership of the writer. Inventory attestation is still required;
        # this wrapper cannot fence a process launched through another entry.
        if os.name == 'nt':
            # Windows exec does not preserve POSIX replacement/wait semantics
            # or reliably quote a multiword argument. Keep ownership and use
            # subprocess's native list-to-command-line conversion instead.
            import subprocess
            return subprocess.run(args.launch,creationflags=subprocess.CREATE_NO_WINDOW).returncode
        os.execvpe(args.launch[0],args.launch,os.environ)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
