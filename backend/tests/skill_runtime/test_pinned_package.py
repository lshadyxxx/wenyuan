from pathlib import Path
from types import SimpleNamespace
import shutil
import pytest
from app.modules.skill_runtime.loader import load_package,snapshot,task_package,SkillInvalid


def test_task_uses_immutable_rules_but_live_revocation_still_wins(tmp_path):
    directory=tmp_path/'new-product-profit'
    shutil.copytree(Path(__file__).resolve().parents[3]/'skills/new-product-profit',directory)
    package=load_package(directory)
    entry=SimpleNamespace(origin_path=directory,status='registered',name=package['name'])
    task=SimpleNamespace(skill_sha256=package['content_sha256'],runtime={'package_snapshot':snapshot(package)})
    path=directory/'references/sop.md';path.write_text('new business instructions',encoding='utf-8')
    assert task_package(entry,task)['content_sha256']==package['content_sha256']
    assert task_package(entry)['content_sha256']!=package['content_sha256']
    entry.status='missing'
    with pytest.raises(SkillInvalid):task_package(entry,task)
    entry.status='registered';path.unlink()
    with pytest.raises(SkillInvalid):task_package(entry,task)


def test_tampered_snapshot_and_removed_tool_permission_are_rejected(tmp_path):
    directory=tmp_path/'supplier-quote-compare'
    shutil.copytree(Path(__file__).resolve().parents[3]/'skills/supplier-quote-compare',directory)
    package=load_package(directory);entry=SimpleNamespace(origin_path=directory,status='registered',name=package['name'])
    task=SimpleNamespace(skill_sha256=package['content_sha256'],runtime={'package_snapshot':snapshot(package)})
    path=directory/'references/sop.md';path.write_text('updated rules',encoding='utf-8')
    task.runtime['package_snapshot']['package']['body']='tampered'
    with pytest.raises(SkillInvalid,match='integrity'):task_package(entry,task)
    task.runtime={'package_snapshot':snapshot(package)}
    import yaml
    manifest=directory/'wenyuan.yaml';data=yaml.safe_load(manifest.read_text(encoding='utf-8'))
    data['knowledge']=False
    for stage in data['stages']:stage['allowed_tools']=[x for x in stage['allowed_tools'] if x!='kb.search']
    data['operation_dependencies'].pop('kb.search')
    manifest.write_text(yaml.safe_dump(data,allow_unicode=True),encoding='utf-8')
    with pytest.raises(SkillInvalid,match='permissions'):task_package(entry,task)
