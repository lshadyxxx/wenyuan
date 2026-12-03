"""Describe the selected Skill without starting or changing a business task."""
import re
from uuid import UUID

from app.core.qa_errors import QAFailure
from app.modules.accounts.models import Account
from app.modules.capabilities.models import CapabilityEntry
from app.modules.capabilities.registry import granted
from app.modules.skill_runtime.loader import load_package, SkillInvalid


def is_usage_question(question, entry):
    text = re.sub(r'\s+', '', question).strip('。！？?!')
    text = re.sub(r'^(?:请问|请|帮我)[，,、]*', '', text)
    names = ['这个技能', '该技能', '当前技能', '所选技能', '技能', '这个',
        entry.name, (entry.manifest or {}).get('display_name', entry.name)]
    subject = '(?:' + '|'.join(re.escape(name) for name in names) + ')'
    patterns = [
        subject + r'(?:怎么用|如何使用|怎么使用|如何操作|能做什么|可以做什么|有什么用|有什么功能|有哪些功能|需要哪些参数|需要什么参数|的使用方法|的用法)(?:呢|啊|呀|吗)?',
        r'(?:怎么用|如何使用|怎么使用|如何操作)' + subject,
        r'(?:介绍|说明|解释)(?:一下)?' + subject + r'(?:的用法|的使用方法|的功能)?',
    ]
    return any(re.fullmatch(pattern, text, flags=re.IGNORECASE) for pattern in patterns)


async def explain_usage(execution):
    async with execution.factory() as db, db.begin():
        run = await execution.locked(db)
        frozen = run.execution_context['skill']
        entry = await db.get(CapabilityEntry, UUID(frozen['entry_id']), populate_existing=True)
        account = await db.get(Account, UUID(run.execution_context['principal_id']))
        if entry is None or not await granted(db, account, entry.id):
            raise QAFailure('grant_revoked', '当前账号已无权使用此技能。')
        try:
            package = load_package(entry.origin_path, execution.settings.skill_max_bytes)
        except SkillInvalid:
            raise QAFailure('skill_unavailable', '技能说明当前不可用，请联系管理员检查技能文件。') from None
        if package['content_sha256'] != frozen['content_sha256']:
            raise QAFailure('skill_changed', '技能已更新，请重新选择后查看使用说明。')
        manifest = package['manifest']
        schema = manifest['inputs']
        required = set(schema.get('required', []))
        lines = [f"**{manifest['display_name']}**", '', package['description'], '', '**所需参数**', '']
        for key, field in schema.get('properties', {}).items():
            label = field.get('description', key)
            requirement = '必填' if key in required else '选填'
            lines.append(f'- {label}（{requirement}）')
        lines += ['', '**使用方法**', '',
            '1. 直接描述要处理的业务，并提供已确定的参数。',
            '2. 缺少参数时，在任务卡片填写，或在聊天中补充。',
            '3. 出现确认或候选选择时，提交后继续执行。',
            '4. 结果生成后，可以修改参数重新处理，或追问已保存结果的依据。',
            '', '准备开始时，可以说“开始' + manifest['display_name'] + '”，并附上已确定的参数。']
        from app.modules.qa.planning_contracts import ResultContext
        result = ResultContext.model_validate(dict(version=1,
            task_results=[dict(task_id='t1', outcome='ready', actual_route='direct_response')],
            skill=dict(name=entry.name, display_name=manifest['display_name']),
        )).model_dump(mode='json')
        run.result_context = result
    await execution.write('answer_delta', dict(delta='\n'.join(lines)))
    return dict(skill_result=result, skill_handled=True)
