"""Enforce the dependency direction introduced by the staged backend refactor."""
from support.paths import APP_ROOT
import ast


APP = APP_ROOT


def imported_modules(path):
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield node.module or ''
            yield from (f'{node.module}.{alias.name}' for alias in node.names)


def test_business_code_does_not_import_http_routes():
    violations = []
    for path in APP.rglob('*.py'):
        relative = path.relative_to(APP)
        if relative.parts[0] == 'api' or path.name in {'main.py', 'bootstrap.py'}:
            continue  # Only application assembly may import HTTP entry points.
        for imported in imported_modules(path):
            if imported.startswith('app.api') or any(part.endswith('router') for part in imported.split('.')):
                violations.append(f'{relative}: {imported}')
    assert not violations, '\n'.join(violations)


def test_new_business_modules_have_no_transport_imports():
    violations = []
    for path in (APP / 'modules').rglob('*.py'):
        for imported in imported_modules(path):
            if imported.split('.')[0] in {'fastapi', 'starlette', 'celery'}:
                violations.append(f'{path.relative_to(APP)}: {imported}')
    assert not violations, '\n'.join(violations)


def test_knowledge_base_router_delegates_database_operations():
    path = APP / 'api/v1/knowledge_bases/router.py'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    assert not any(name in {'sqlalchemy.select', 'sqlalchemy.update', 'sqlalchemy.delete'}
                   for name in imported_modules(path))
    assert not any(isinstance(node, ast.Attribute) and node.attr in {'commit', 'rollback', 'execute', 'scalar', 'scalars'}
                   for node in ast.walk(tree))


def test_business_and_processing_do_not_depend_on_entry_points():
    violations = []
    for folder in ('modules', 'processing'):
        for path in (APP / folder).rglob('*.py'):
            for imported in imported_modules(path):
                if imported.startswith(('app.api', 'app.worker', 'app.bootstrap', 'app.main')) or imported.split('.')[0] in {'fastapi', 'starlette', 'celery'}:
                    violations.append(f'{path.relative_to(APP)}: {imported}')
    assert not violations, '\n'.join(violations)


def test_processing_has_no_database_or_integration_dependencies():
    violations = []
    for path in (APP / 'processing').rglob('*.py'):
        for imported in imported_modules(path):
            if imported.startswith(('app.db', 'app.integrations', 'app.modules')) or imported.split('.')[0] == 'sqlalchemy':
                violations.append(f'{path.relative_to(APP)}: {imported}')
    assert not violations, '\n'.join(violations)


def test_http_routers_delegate_database_operations():
    for path in (APP / 'api/v1').rglob('*router.py'):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        assert not any(name in {'sqlalchemy.select', 'sqlalchemy.update', 'sqlalchemy.delete'} for name in imported_modules(path)), path
        assert not any(isinstance(node, ast.Attribute) and node.attr in {'commit', 'rollback', 'execute', 'scalar', 'scalars'} for node in ast.walk(tree)), path


def test_tests_never_import_other_test_implementations():
    tests = APP.parent / 'tests'
    violations = []
    for path in tests.rglob('*.py'):
        for imported in imported_modules(path):
            if any(part.startswith('test_') for part in imported.split('.')):
                violations.append(f'{path.relative_to(tests)}: {imported}')
    assert not violations, '\n'.join(violations)
