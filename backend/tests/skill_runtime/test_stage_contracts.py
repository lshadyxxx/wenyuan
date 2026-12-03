from pathlib import Path
import shutil
import pytest
import yaml
from app.modules.skill_runtime.loader import load_package,SkillInvalid,resources_for


@pytest.mark.parametrize('change',['order','tools','resume','checks'])
def test_unsupported_stage_contract_is_not_silently_accepted(tmp_path,change):
    directory=tmp_path/'new-product-profit'
    shutil.copytree(Path(__file__).resolve().parents[3]/'skills/new-product-profit',directory)
    path=directory/'wenyuan.yaml';data=yaml.safe_load(path.read_text(encoding='utf-8'))
    if change=='order':data['stages'][0],data['stages'][1]=data['stages'][1],data['stages'][0]
    if change=='tools':data['stages'][0]['allowed_tools']=['calc.profit']
    if change=='resume':data['stages'][1]['resumable_at']='arbitrary_script'
    if change=='checks':data['stages'][3]['completion_checks']=['model_says_done']
    path.write_text(yaml.safe_dump(data,allow_unicode=True),encoding='utf-8')
    with pytest.raises(SkillInvalid):load_package(directory)


def test_stage_declared_resources_define_disclosure():
    package=load_package(Path(__file__).resolve().parents[3]/'skills/new-product-profit')
    assert set(resources_for(package,'verify'))==set(resources_for(package,'compose'))
    assert set(resources_for(package,'inputs')).isdisjoint(resources_for(package,'act'))
