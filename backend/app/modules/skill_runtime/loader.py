"""Read explicitly configured Skill packages with bounded, contained IO."""
import hashlib
from pathlib import Path
import re

from jsonschema import Draft202012Validator
import yaml


class SkillInvalid(ValueError):
    pass


def read_file(root, relative, limit):
    root, relative = Path(root), Path(relative)
    if relative.is_absolute() or '..' in relative.parts or root.is_symlink() or root.is_junction():
        raise SkillInvalid('reference_path_rejected')
    target, current = root / relative, root
    for part in relative.parts:
        current = current / part
        if current.is_symlink() or current.is_junction():
            raise SkillInvalid('symlink_rejected')
    if not target.resolve().is_relative_to(root.resolve()):
        raise SkillInvalid('reference_path_rejected')
    try:
        with target.open('rb') as stream:
            data = stream.read(limit + 1)
    except OSError:
        raise SkillInvalid('file_unavailable') from None
    if len(data) > limit:
        raise SkillInvalid('file_too_large')
    return data


def load_package(directory, max_bytes=65536):
    directory = Path(directory)
    md = read_file(directory, 'SKILL.md', max_bytes)
    config_bytes = read_file(directory, 'wenyuan.yaml', max_bytes)
    try:
        sections = md.decode('utf-8').split('---', 2)
        if len(sections) != 3 or sections[0].strip():
            raise SkillInvalid('frontmatter_required')
        front, config = yaml.safe_load(sections[1]), yaml.safe_load(config_bytes)
        if not isinstance(front, dict) or not isinstance(config, dict):
            raise SkillInvalid('invalid_yaml')
        name = front.get('name', '')
        if not isinstance(name, str) or len(name) > 64 or not re.fullmatch(r'[a-z0-9]+(-[a-z0-9]+)*', name):
            raise SkillInvalid('invalid_name')
        if name != directory.name:
            raise SkillInvalid('name_directory_mismatch')
        description = front.get('description', '')
        if not isinstance(description, str) or not description.strip() or len(description) > 1024:
            raise SkillInvalid('invalid_description')
        if set(front) - {'name', 'description', 'license', 'metadata'}:
            raise SkillInvalid('unsupported_frontmatter')
        if 'metadata' in front and (not isinstance(front['metadata'], dict) or any(
                not isinstance(key, str) or not isinstance(value, str) for key, value in front['metadata'].items())):
            raise SkillInvalid('invalid_metadata')
        if config.get('domain') not in ('sales', 'supply_chain', 'other') or not isinstance(config.get('display_name'), str):
            raise SkillInvalid('invalid_manifest')
        schema = config['inputs']
        Draft202012Validator.check_schema(schema)
        if schema.get('type') != 'object':
            raise SkillInvalid('inputs_must_be_object')
        for field in ('tools', 'builtins'):
            if not isinstance(config.get(field), list) or not all(isinstance(item, str) for item in config[field]):
                raise SkillInvalid('invalid_tool_list')
        if any(not re.fullmatch(r'[a-z0-9-]{1,32}[.][A-Za-z0-9_.-]+', item) for item in config['tools']):
            raise SkillInvalid('invalid_tool_name')
        if type(config.get('knowledge')) is not bool:
            raise SkillInvalid('invalid_knowledge_flag')
        dependencies = config.get('input_dependencies', {})
        interaction = config.get('interaction', {})
        properties = schema.get('properties', {})
        if (not isinstance(dependencies, dict) or any(key not in properties or not isinstance(values, list)
                or any(value not in properties or value == key for value in values) for key, values in dependencies.items())):
            raise SkillInvalid('invalid_input_dependencies')
        if (not isinstance(interaction, dict) or set(interaction)-{'confirm_inputs'}
                or not isinstance(interaction.get('confirm_inputs', []), list)
                or any(key not in properties for key in interaction.get('confirm_inputs', []))):
            raise SkillInvalid('invalid_interaction')
        examples = config.get('routing_examples')
        if examples is not None and (not isinstance(examples, dict) or set(examples) != {'use', 'skip'}
                or any(not isinstance(values, list) or not 1 <= len(values) <= 3
                    or len(set(map(str, values))) != len(values)
                    or any(not isinstance(value, str) or value != value.strip() or not 1 <= len(value) <= 60
                        for value in values) for values in examples.values())):
            raise SkillInvalid('invalid_routing_examples')
        resources = config.get('resources', {})
        if not isinstance(resources, dict) or set(resources) - {'consult','inputs','act','compose','recovery'}:
            raise SkillInvalid('invalid_resource_purposes')
        if any(not isinstance(v, list) or any(not isinstance(x, str) for x in v) for v in resources.values()):
            raise SkillInvalid('invalid_resource_index')
        declared = set(config['tools']+config['builtins']+(['kb.search'] if config['knowledge'] else []))
        stages = config.get('stages',[])
        if config.get('manifest_version',1) not in (1,2):
            raise SkillInvalid('unsupported_manifest_version')
        if stages:
            ids = [stage['id'] for stage in stages]
            if ids != ['inputs','act','compose','verify']:
                raise SkillInvalid('invalid_stages')
            resumable={'inputs':'collect_inputs','act':'tool_loop','compose':'compose','verify':'verify'}
            for stage in stages:
                if (set(stage)-{'id','allowed_tools','resources','dependencies','required_inputs','completion_checks','resumable_at'}
                        or not set(stage.get('allowed_tools',[])) <= declared
                        or stage['id']!='act' and stage.get('allowed_tools')
                        or stage.get('resumable_at',resumable[stage['id']]) != resumable[stage['id']]
                        or not set(stage.get('completion_checks',[])) <= {'sources','calculation','required_tools'}
                        or not set(stage.get('resources',[])) <= set(resources)
                        or not set(stage.get('dependencies',[])) <= set(ids)
                        or stage['id'] in stage.get('dependencies',[])
                        or not set(stage.get('required_inputs',[])) <= set(properties)):
                    raise SkillInvalid('invalid_stage_contract')
            visited = set()
            for stage in stages:
                if not set(stage.get('dependencies',[])) <= visited:
                    raise SkillInvalid('stage_dependencies_out_of_order')
                visited.add(stage['id'])
        for tool, fields in config.get('operation_dependencies',{}).items():
            if tool not in declared or not isinstance(fields,list) or not set(fields) <= set(properties):
                raise SkillInvalid('invalid_operation_dependencies')
        completion = config.get('completion',{})
        if completion.get('source_binding') not in (None,'strict-v1'):
            raise SkillInvalid('unsupported_source_binding')
        if not set(completion.get('required_tools',[])) <= declared:
            raise SkillInvalid('invalid_completion_tools')
        references = {}
        for relative in re.findall(r'\]\(([^)]+)\)', sections[2]):
            if '://' not in relative and not relative.startswith('#'):
                path = relative.split('#')[0]
                references[path] = read_file(directory, path, 65536)
                if len(references) > 16 or sum(map(len, references.values())) > max_bytes * 4:
                    raise SkillInvalid('references_too_large')
        for purpose, paths in resources.items():
            for path in paths:
                references[path] = read_file(directory, path, max_bytes)
        if completion.get('result_schema'):
            references[completion['result_schema']] = read_file(directory,completion['result_schema'],max_bytes)
            import json
            Draft202012Validator.check_schema(json.loads(references[completion['result_schema']]))
        if len(references) > 32 or sum(map(len, references.values())) > max_bytes * 4:
            raise SkillInvalid('references_too_large')
        references = {path: data.decode('utf-8') for path, data in references.items()}
    except SkillInvalid:
        raise
    except Exception:
        raise SkillInvalid('invalid_package_schema') from None
    separator = bytes([10]) + b'--wenyuan.yaml--' + bytes([10])
    digest = hashlib.sha256(md + separator + config_bytes)
    for path, data in sorted(references.items()):
        digest.update(bytes([0]) + path.encode('utf-8') + bytes([0]) + data.encode('utf-8'))
    return {'name': name, 'description': description, 'body': sections[2].strip(),
        'references': references,
        'content_sha256': digest.hexdigest(), 'manifest': {'frontmatter': front, **config}}


def discover(settings):
    root = Path(settings.skills_dir)
    if not root.is_dir() or root.is_symlink():
        return []
    result = []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir() or directory.is_symlink():
            continue
        item = {'source': 'skill', 'name': directory.name, 'origin_path': str(directory),
            'access': 'read', 'status': 'registered', 'manifest': {}, 'description': ''}
        try:
            package = load_package(directory, settings.skill_max_bytes)
            item.update({key: value for key, value in package.items() if key not in ('body', 'references')})
        except SkillInvalid as error:
            item.update(status='invalid', status_reason=str(error))
        result.append(item)
    return result


def resources_for(package, purpose):
    """Disclose only indexed resources for this purpose; legacy links load in act."""
    index = package['manifest'].get('resources')
    stage=next((s for s in package['manifest'].get('stages',[]) if s['id']==purpose),None)
    purposes=stage.get('resources',[]) if stage else [purpose]
    paths = list(dict.fromkeys(path for key in purposes for path in index.get(key,[]))) if index is not None else (list(package['references']) if purpose == 'act' else [])
    return {path: package['references'][path] for path in paths}

def resource_receipt(package, purpose):
    return [dict(path=path, purpose=purpose, package_sha256=package['content_sha256'],
                 sha256=hashlib.sha256(text.encode('utf-8')).hexdigest())
            for path,text in resources_for(package,purpose).items()]


def snapshot(package):
    """A bounded private task snapshot; not part of the client task view."""
    import json
    data=json.loads(json.dumps(package,ensure_ascii=False))
    digest=hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return dict(package=data,snapshot_sha256=digest)


def task_package(entry, task=None, max_bytes=65536):
    """Pin execution rules, never cache authorization or package availability."""
    import json
    if entry is None or entry.status!='registered':
        raise SkillInvalid('skill_unavailable')
    current=load_package(entry.origin_path,max_bytes)
    if task is None or current['content_sha256']==task.skill_sha256:
        return current
    saved=(task.runtime or {}).get('package_snapshot') or {}
    data=saved.get('package')
    if not data or data.get('content_sha256')!=task.skill_sha256 or data.get('name')!=entry.name:
        raise SkillInvalid('pinned_version_unavailable')
    encoded=json.dumps(data,sort_keys=True,ensure_ascii=False).encode()
    if len(encoded)>max_bytes*12 or hashlib.sha256(encoded).hexdigest()!=saved.get('snapshot_sha256'):
        raise SkillInvalid('pinned_version_integrity_failed')
    # Current declaration may remove permissions; retained text cannot restore them.
    old=data['manifest'];live=current['manifest']
    if not set(old['tools']+old['builtins'])<=set(live['tools']+live['builtins']) or old['knowledge'] and not live['knowledge']:
        raise SkillInvalid('pinned_version_permissions_changed')
    return data
