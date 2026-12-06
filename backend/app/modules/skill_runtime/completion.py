"""Application-owned business completion; model prose cannot declare success."""
import json
from jsonschema import Draft202012Validator


def evaluate(package, trace, references, *, verified, blocked=False):
    policy = package['manifest'].get('completion', {})
    steps = [s for s in trace['steps'] if s['status']=='ran' and not s.get('truncated')]
    missing = []
    for tool in policy.get('required_tools', []):
        rows = [s for s in steps if s['tool']==tool]
        if not rows or all(s['kind']=='mcp' and not s.get('result',{}).get('records') for s in rows):
            missing.append('缺少有效工具结果：'+tool)
    if policy.get('knowledge_required') and not references:
        missing.append('缺少业务规则知识库来源')
    for s in steps:
        if s['kind']=='mcp' and (not s['result'].get('as_of') or not s['result'].get('data_label')):
            missing.append('缺少数据时点或标签：'+s['tool'])
    if not verified:
        missing.append('正文来源校验尚未通过')
    if blocked:
        missing.append('业务执行仍有阻断或未完成步骤')
    calc = [s for s in steps if s['kind']=='calc']
    if not calc:
        missing.append('缺少有效计算结果')
    if policy.get('source_binding'):
        from app.modules.skill_runtime.source_bindings import validate
        for step in calc:
            binding=step.get('source_binding') or {}
            checked=validate(step['tool'],step['result'].get('inputs',{}),trace.get('inputs',{}),steps,references,
                confirmed_scope=binding.get('scope_digest') if not binding.get('scope_confirmation') else None)
            if (not binding.get('bindings') or binding.get('issues') or binding.get('scope_confirmation')
                    or checked['issues'] or checked['scope_confirmation']):
                missing.append('计算参数尚未逐字段绑定有效来源与适用范围')
    if package['name']=='supplier-quote-compare' and calc:
        records = [r for s in steps if s['tool']=='demo-erp.get_supplier_quotes' for r in s['result'].get('records',[])]
        contracts = {r.get('supplier_id') for s in steps if s['tool']=='demo-erp.get_purchase_contract' for r in s['result'].get('records',[])
            if r.get('status')=='valid' and r.get('expires_on','') >= calc[-1]['result'].get('inputs',{}).get('as_of_date','9999')}
        quoted = {r.get('supplier_id'):r for r in records}
        supplied = calc[-1]['result'].get('inputs',{}).get('quotes',[])
        if {q.get('supplier_id') for q in supplied} != set(quoted):
            missing.append('计算未覆盖全部已取得的报价，只能作为局部比较')
        for q in supplied:
            original = quoted.get(q.get('supplier_id'),{})
            if any(q.get(k)!=original.get(k) for k in ('currency','moq','lead_time_days','valid_until','tiers')):
                missing.append('计算报价与原始记录不一致：'+str(q.get('supplier_id')))
            if q.get('supplier_id') not in contracts:
                missing.append('缺少供应商合同口径：'+str(q.get('supplier_id')))
        if not calc[-1]['result'].get('outputs',{}).get('ranked'):
            missing.append('没有满足数量和有效期的可比报价')
    if package['name'] == 'reorder-final-review' and calc:
        result = calc[-1]['result']
        inputs = result.get('inputs', {})
        identity = inputs.get('reorder_id')
        reorders = [row for step in steps if step['tool'] == 'demo-hub.pur_list_reorders'
            for row in step['result'].get('records', []) if row.get('reorder_id') == identity]
        if not reorders or any(row.get('state') != 8 for row in reorders):
            missing.append(f'翻单不在待终审状态：{identity}')
        accounting_platforms = {row.get('platform') for row in inputs.get('accounting', [])}
        for row in reorders:
            for platform in (value.strip() for value in row.get('platforms', '').split(',')):
                if platform and platform not in accounting_platforms:
                    missing.append(f'缺少平台核算：{platform}')
        if not result.get('outputs', {}).get('verdict'):
            missing.append('缺少翻单终审结论')
    useful = any(s['kind']=='calc' or s['kind']=='mcp' and s.get('result',{}).get('records') for s in steps) or bool(references)
    result = dict(outcome='complete' if not missing else 'partial' if useful else 'blocked',
        sources=[s['id'] for s in steps]+[f"K{r['ref_no']}" for r in references],
        missing_requirements=list(dict.fromkeys(missing)),completed_steps=[s['tool'] for s in steps],
        validation={'source_verified':verified,'completion_passed':not missing},
        as_of=[s['result']['as_of'] for s in steps if s['kind']=='mcp' and s['result'].get('as_of')])
    schema_path = policy.get('result_schema')
    if schema_path:
        Draft202012Validator(json.loads(package['references'][schema_path])).validate(result)
    return result
