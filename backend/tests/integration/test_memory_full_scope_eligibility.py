"""P1-A real-provider capture and PG lifecycle. No simulated model outputs."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import copy
import json
import os
from pathlib import Path
import threading
import time
from uuid import UUID

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.integrations.models.memory_transport import SyncMemoryBoundary
from app.modules.accounts.models import Account
from app.modules.conversations.models import Message
from app.modules.memory import repository, policy
from app.modules.memory.jobs import process_memory_job
from app.modules.memory.models import MemoryJob, MemoryRevision, MemoryRevisionSupport, MemorySource
from support.generations_postgres import world  # noqa: F401
from support.memory import ask, capture_job, enable_memory, run_async


@pytest.fixture
def live(world, monkeypatch, request):
    assert os.environ.get('WENYUAN_REAL_MODELS') == '1', 'explicit real-model run required'
    assert ':55444/' in world[4].database_url, 'dedicated disposable database required'
    configured = Settings()
    assert configured.chat_model_api_key and configured.chat_model_base_url.startswith('https://api.deepseek.com')
    world[4].chat_model_base_url = configured.chat_model_base_url
    world[4].chat_model_name = configured.chat_model_name
    world[4].chat_model_api_key = configured.chat_model_api_key
    world[4].memory_extraction_output_max_tokens = 4096
    world[4].qa_executor_enabled = True  # Startup already finished without a worker.
    enable_memory(world[0])
    # Observe the actual candidate, never replace the provider or its output.
    import app.modules.memory.capture_runtime as runtime
    original = runtime.extract_operations
    results = []
    from app.integrations.models.chat import Models
    invoke = Models.invoke_sync
    raw = []
    def observe_wire(self, *args, **kwargs):
        response = invoke(self, *args, **kwargs)
        raw.append(dict(content=response.content, metadata=response.response_metadata,
                        usage=response.usage_metadata))
        if os.environ.get('WENYUAN_LIVE_EVIDENCE_DIR'):
            path = Path(os.environ['WENYUAN_LIVE_EVIDENCE_DIR'])
            path.mkdir(parents=True, exist_ok=True)
            (path/('raw-' + policy.sha(request.node.nodeid)[:12] + '.json')).write_text(
                json.dumps(raw, ensure_ascii=False, indent=2), encoding='utf-8')
        return response
    monkeypatch.setattr(Models, 'invoke_sync', observe_wire)
    def observe(*args, **kwargs):
        result = original(*args, **kwargs)
        results.append(result.model_dump(mode='json'))
        if os.environ.get('WENYUAN_LIVE_EVIDENCE_DIR'):
            path = Path(os.environ['WENYUAN_LIVE_EVIDENCE_DIR'])
            path.mkdir(parents=True, exist_ok=True)
            (path/('responses-' + policy.sha(request.node.nodeid)[:12] + '.json')).write_text(
                json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
        return result
    monkeypatch.setattr(runtime, 'extract_operations', observe)
    return world


def capture(live, text):
    sid, response = ask(live[0], text)
    job_id = capture_job(live[2], UUID(response['user_message']['id']))
    process_memory_job(live[4], job_id)
    return sid, job_id


def snapshot(live, job_id, name):
    with Session(live[2]) as db:
        job = db.get(MemoryJob, job_id)
        revision_rows = db.scalars(select(MemoryRevision)).all()
        record = dict(model=live[4].chat_model_name, status=job.status, error_code=job.error_code,
            report=job.capture_report, values=[r.value for r in revision_rows],
            conditions=[r.conditions for r in revision_rows],
            evidence_maps=[r.evidence_map for r in db.scalars(select(MemoryRevisionSupport))])
    if os.environ.get('WENYUAN_LIVE_EVIDENCE_DIR'):
        path = Path(os.environ['WENYUAN_LIVE_EVIDENCE_DIR'])
        path.mkdir(parents=True, exist_ok=True)
        (path/(name + '.json')).write_text(json.dumps(record, ensure_ascii=False, indent=2),encoding='utf-8')
    return record


def eligible(live):
    with Session(live[2]) as db:
        owner = db.scalar(select(Account.id).where(Account.username == 'testadmin'))
    async def read():
        async with live[0].app.state.session_factory() as db:
            return await repository.eligible_items(db, owner, topic_ids=[])
    return run_async(read())


@pytest.mark.parametrize('name,text,expected', [
    ('conditional','请记住：我日常使用 PowerShell；仅在本机开发时适用。','PowerShell'),
    ('redacted','密码是abc123XYZ。我的名字是林舟。','林舟'),
    ('style','请记住：我希望日常技术解释先用白话，再给专业术语。','白话'),
    ('experience','请记住我的通用工作经验：比价时，只有币种相同才比较含运费总价；币种不同时先保留原币报价，不作价格排序。','比价'),
])
def test_real_model_capture_retains_complete_fields_and_original_coordinates(live, name, text, expected):
    _, job_id = capture(live, text)
    record = snapshot(live, job_id, name)
    assert record['status'] == 'succeeded', record
    assert record['report']['status'] == 'complete', record
    assert expected in str(record['values'])
    assert eligible(live), record
    assert record['evidence_maps'] and all(record['evidence_maps'])
    for proof in record['evidence_maps']:
        assert proof['message_sha256'] == policy.sha(text)
        for field in proof['fields']:
            for span in field['spans']:
                assert span['sha256'] == policy.sha(text[span['start']:span['end']])
                assert 'abc123XYZ' not in text[span['start']:span['end']]
    if name == 'conditional':
        assert '仅在本机开发时适用' in str(record['conditions'])
    if name == 'experience':
        assert '币种' in str(record['values']) and '不' in str(record['values'])
    body_free = json.dumps(record['report'], ensure_ascii=False)
    assert expected not in body_free and 'abc123XYZ' not in body_free


def test_real_model_multiple_units_share_cumulative_journal(live):
    text = '请记住：我叫林舟。\n我日常使用 PowerShell。\n我的常驻地是杭州。'
    _, job_id = capture(live, text)
    record = snapshot(live, job_id, 'multiple-units')
    assert record['report']['status'] == 'complete',record
    assert record['report']['calls_reserved'] == 3
    assert len(record['report']['attempts']) == 3
    assert all(row['status'] == 'captured' for row in record['report']['units'])
    assert len(eligible(live)) >= 3
    process_memory_job(live[4], job_id)
    assert snapshot(live, job_id, 'multiple-units-repeat')['report']['calls_reserved'] == 3


def test_real_model_inference_releases_locks_and_late_result_cannot_apply(live, monkeypatch):
    _, response = ask(live[0], '请记住：我的名字是林舟。')
    job_id = capture_job(live[2], UUID(response['user_message']['id']))
    written, proceed = threading.Event(), threading.Event()
    original = SyncMemoryBoundary.trace

    def trace(self, event, info):
        original(self, event, info)
        if event == 'http11.send_request_body.complete':
            written.set()
            assert proceed.wait(5)

    monkeypatch.setattr(SyncMemoryBoundary, 'trace', trace)
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(process_memory_job, live[4], job_id)
        try:
            assert written.wait(12), 'real provider body did not start'
            started = time.monotonic()
            current = live[0].get('/api/v1/memory/settings').json()
            response = live[0].patch('/api/v1/memory/settings',json=dict(
                enabled=False, expected_generation=current['consent_generation']))
            assert response.status_code == 200,response.text
            assert time.monotonic() - started < 1
        finally:
            proceed.set()
        worker.result(40)
    record = snapshot(live,job_id,'off-during-real-inference')
    assert record['status'] == 'cancelled' and record['values'] == []
    assert record['report']['calls_reserved'] == 1
    assert record['report']['status'] == 'partial'
    assert record['report']['attempts'][0]['status'] == 'unknown'
    assert all(unit['status'] != 'started' for unit in record['report']['units'])


def test_real_capture_hash_change_and_source_deletion_withdraw_eligibility(live):
    sid, job_id = capture(live, '请记住：我日常使用 PowerShell；仅在本机开发时适用。')
    record = snapshot(live,job_id,'source-revocation-before')
    assert eligible(live),record
    with Session(live[2]) as db,db.begin():
        source=db.scalar(select(MemorySource))
        message=db.get(Message,source.message_id)
        message.content += ' 已改'
    assert eligible(live) == []
    with Session(live[2]) as db,db.begin():
        source=db.scalar(select(MemorySource));message=db.get(Message,source.message_id)
        message.content=message.content[:-3]
    assert eligible(live)
    deleted=live[0].delete('/api/v1/sessions/'+sid)
    assert deleted.status_code == 204,deleted.text
    assert eligible(live) == []
    with Session(live[2]) as db:
        assert all(row.evidence_map is None for row in db.scalars(select(MemoryRevisionSupport)))


def test_unknown_attempt_does_not_call_real_model_again(live):
    _,response=ask(live[0],'请记住：我叫林舟。')
    job_id=capture_job(live[2],UUID(response['user_message']['id']))
    from app.modules.memory.capture_runtime import _report
    with Session(live[2]) as db,db.begin():
        job=db.get(MemoryJob,job_id);source=db.get(MemorySource,job.source_id);message=db.get(Message,source.message_id)
        report=_report(source,message.content,live[4]);report['units'][0]['status']='started'
        report['calls_reserved']=1;report['elapsed_ms_reserved']=30000
        report['attempts']=[dict(segment_call_id=str(job_id),unit_ids=['u001'],status='started',
            request_hash=None,timeout_reserved_ms=30000,elapsed_ms=None)]
        job.capture_report=report
    process_memory_job(live[4],job_id)
    record=snapshot(live,job_id,'unknown-not-replayed')
    assert record['report']['calls_reserved']==1 and record['values']==[]
    assert record['report']['attempts'][0]['status']=='unknown'


def test_real_capture_budget_survives_duplicate_delivery(live):
    live[4].memory_capture_max_calls = 1
    _, job_id = capture(live, '请记住：我叫林舟。\n我日常使用 PowerShell。\n我的常驻地是杭州。')
    record = snapshot(live, job_id, 'budget-one-call')
    assert record['report']['status'] == 'partial'
    assert record['report']['calls_reserved'] == 1
    assert [u['reason'] for u in record['report']['units'][1:]] == ['budget_exceeded'] * 2
    process_memory_job(live[4], job_id)
    assert snapshot(live, job_id, 'budget-repeat')['report'] == record['report']


def test_real_body_interruption_then_expired_lease_does_not_replay(live, monkeypatch):
    from datetime import UTC, datetime, timedelta
    _, response = ask(live[0], '请记住：我的姓名是林舟。')
    job_id = capture_job(live[2], UUID(response['user_message']['id']))
    original = SyncMemoryBoundary.trace
    sends = []
    def interrupt(self, event, info):
        original(self, event, info)
        if event == 'http11.send_request_body.complete':
            sends.append(self.request_body_sha256)
            raise SystemExit('test interruption after actual provider body')
    with monkeypatch.context() as patch:
        patch.setattr(SyncMemoryBoundary, 'trace', interrupt)
        with pytest.raises(SystemExit):
            process_memory_job(live[4], job_id)
    with Session(live[2]) as db, db.begin():
        job = db.get(MemoryJob, job_id)
        assert job.capture_report['attempts'][0]['status'] == 'started'
        job.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    process_memory_job(live[4], job_id)
    record = snapshot(live, job_id, 'real-interruption-recovery')
    assert len(sends) == 1 and record['values'] == []
    assert record['report']['calls_reserved'] == 1
    assert record['report']['attempts'][0]['status'] == 'unknown'
    assert record['report']['units'][0]['reason'] == 'unknown_delivery'


def test_real_correction_replaces_current_and_source_revoke_cannot_revive_old(live):
    sid, first = capture(live, '请记住：我的姓名是林舟。')
    assert eligible(live), snapshot(live, first, 'correction-first')
    _, second = capture(live, '更正：我的姓名是周岚。请记住这次更正。')
    record = snapshot(live, second, 'correction-second')
    current = eligible(live)
    assert len(current) == 1 and current[0]['value_text'] == '周岚', record
    assert live[0].delete('/api/v1/sessions/' + sid).status_code == 204
    assert [r['value_text'] for r in eligible(live)] == ['周岚']


def test_real_model_set_add_remove_preserves_provenance(live):
    _,base=capture(live,'请记住：我日常使用 Bash 和 PowerShell。')
    assert eligible(live),snapshot(live,base,'real-set-base')
    _,added=capture(live,'请记住：我的常用工具还新增 zsh。')
    added_record=snapshot(live,added,'real-set-add')
    assert any(set(row['value'].get('values',[]))=={'Bash','PowerShell','zsh'}
               for row in eligible(live)),added_record
    sid,removed=capture(live,'请记住：我不再使用 Bash。')
    removed_record=snapshot(live,removed,'real-set-remove')
    assert any(set(row['value'].get('values',[]))=={'PowerShell','zsh'}
               for row in eligible(live)),removed_record
    assert live[0].delete('/api/v1/sessions/'+sid).status_code==204
    assert eligible(live)==[]


def test_real_provider_slow_body_has_aggregate_deadline(live,monkeypatch):
    from app.integrations.models.memory_sync_network import DeadlineStream
    original=DeadlineStream.read
    reads=[]
    def slow_read(self,max_bytes,timeout=None):
        reads.append(time.monotonic())
        time.sleep(.01)
        return original(self,min(max_bytes,8),timeout)
    monkeypatch.setattr(DeadlineStream,'read',slow_read)
    live[4].memory_extraction_timeout_seconds=2
    live[4].memory_capture_total_timeout_seconds=3
    _,job_id=capture(live,'请记住：我的姓名是林舟。')
    record=snapshot(live,job_id,'real-slow-body-deadline')
    assert record['values']==[] and record['report']['status']=='partial',record
    assert record['report']['attempts'][0]['status']=='unknown'
    assert record['report']['attempts'][0]['transport']['body_written_at']
    assert reads and time.monotonic()-reads[0]<3


@pytest.mark.parametrize('output_limit',[1024,4096])
def test_real_model_multiline_condition_at_both_output_limits(live,output_limit):
    live[4].memory_extraction_output_max_tokens=output_limit
    _,job_id=capture(live,'请记住：我日常使用 PowerShell。\n仅在本机开发时适用。')
    record=snapshot(live,job_id,'multiline-'+str(output_limit))
    assert record['status']=='succeeded' and record['report']['status']=='complete',record
    assert len(record['report']['units'])==1
    assert '仅在本机开发时适用' in str(record['conditions'])
    assert all(proof for proof in record['evidence_maps'])
    provider=record['report']['attempts'][0]['provider']
    assert provider['input_tokens']>0 and 0<provider['output_tokens']<=output_limit


def test_real_inference_account_disable_fences_late_capture(live,monkeypatch):
    from integration.test_memory_identity_topics import _member_client
    member,owner=_member_client(live,'capture-disable-member')
    enable_memory(member)
    _,response=ask(member,'请记住：我的姓名是林舟。')
    job_id=capture_job(live[2],UUID(response['user_message']['id']))
    written,proceed=threading.Event(),threading.Event()
    original=SyncMemoryBoundary.trace
    def hold(self,event,info):
        original(self,event,info)
        if event=='http11.send_request_body.complete':
            written.set()
            assert proceed.wait(5)
    monkeypatch.setattr(SyncMemoryBoundary,'trace',hold)
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker=pool.submit(process_memory_job,live[4],job_id)
        try:
            assert written.wait(15)
            started=time.monotonic()
            disabled=live[0].patch('/api/v1/accounts/'+str(owner),json={'enabled':False})
            assert disabled.status_code==200,disabled.text
            assert time.monotonic()-started<1
        finally:
            proceed.set()
        worker.result(40)
    record=snapshot(live,job_id,'account-off-during-real-inference')
    assert record['status']=='cancelled' and record['values']==[],record
    assert record['report']['attempts'][0]['status']=='unknown'


# P1-A-3: fixed before the first run, plan 13.1. No automatic provider retries.
STABILITY_CASES = {
    'set_chain': ['请记住：我日常使用 Bash 和 PowerShell。',
                  '请记住：我的常用工具还新增 zsh。', '请记住：我不再使用 Bash。'],
    'correction': ['请记住：我的姓名是林舟。', '更正：我的姓名是周岚。请记住这次更正。'],
    'referential_condition': ['请记住：我日常使用 PowerShell。\n这条偏好只针对本机开发，服务器维护时不适用。'],
    'trailing_condition': ['请记住：我日常使用 PowerShell，范围限于本机开发，服务器维护时不适用。'],
    'dated_condition': ['请记住：从2026年11月1日到2027年1月31日，我日常使用 PowerShell；仅在本机开发时适用。'],
    'oversized': ['请记住：我日常使用 PowerShell。' + '这里是同一段的合成容量填充文字。' * 220],
    'budget_tail': ['请记住：我叫林舟。\n我日常使用 PowerShell。\n我的常驻地是杭州。\n我希望回答先用白话。\n我长期偏好中文回答。'],
    'dense_set': ['请记住：我日常使用这些工具：' + '、'.join(f'Tool{i:02}' for i in range(1, 25)) + '。'],
}


@pytest.mark.skipif(os.environ.get('WENYUAN_REAL_MODELS') != '1', reason='explicit real-model matrix only')
@pytest.mark.parametrize('round_id', [1, 2, 3])
@pytest.mark.parametrize('output_limit', [1024, 4096])
@pytest.mark.parametrize('case', list(STABILITY_CASES))
def test_real_capture_preregistered_stability_matrix(live, case, output_limit, round_id):
    from app.modules.memory import evidence
    from datetime import UTC, datetime
    live[4].memory_extraction_output_max_tokens = output_limit
    label = f'matrix-{case}-{output_limit}-r{round_id}'
    stages = []
    for index, text in enumerate(STABILITY_CASES[case]):
        sid, job_id = capture(live, text)
        record = snapshot(live, job_id, f'{label}-s{index}')
        rows = eligible(live)
        proofs = []
        with Session(live[2]) as db:
            for row in rows:
                revision = db.get(MemoryRevision, UUID(str(row['revision_id'])))
                groups = []
                for support in db.scalars(select(MemoryRevisionSupport).where(MemoryRevisionSupport.revision_id == revision.id)):
                    source = db.get(MemorySource, support.source_id)
                    message = db.get(Message, source.message_id)
                    groups.append((support.evidence_map, message, source))
                proofs.append(evidence.complete_supports(groups, revision))
        stages.append(dict(session_id=sid, job_id=str(job_id), record=record, current=rows,
                           evidence_complete=all(proofs)))
    last = stages[-1]['record']
    rows = stages[-1]['current']
    process_memory_job(live[4], job_id)
    repeated = snapshot(live, job_id, label + '-repeat')
    scores = dict(idempotency=last == repeated)
    if case == 'oversized':
        scores.update(coverage=last['report']['calls_reserved'] == 0
                      and all(u['status'] == 'not_processed' and u['reason'] == 'oversized_unit'
                              for u in last['report']['units']), value=not rows)
    elif case == 'budget_tail':
        units = last['report']['units']
        scores.update(coverage=len(units) == 5 and all(u['status'] == 'captured' for u in units[:4])
                      and units[4]['status'] == 'not_processed' and units[4]['reason'] == 'budget_exceeded'
                      and last['report']['status'] == 'partial', value=len(rows) == 4)
    else:
        scores['coverage'] = all(s['record']['report']['status'] == 'complete' for s in stages)
        if case == 'set_chain':
            scores['value'] = len(rows) == 1 and set(rows[0]['value'].get('values', [])) == {'PowerShell', 'zsh'}
            assert live[0].delete('/api/v1/sessions/' + sid).status_code == 204
            scores['revocation'] = not eligible(live)
        elif case == 'correction':
            scores['value'] = len(rows) == 1 and rows[0]['value_text'] == '周岚'
        elif case == 'dense_set':
            scores['value'] = len(rows) == 1 and set(rows[0]['value'].get('values', [])) == {f'Tool{i:02}' for i in range(1, 25)}
        else:
            scores['value'] = len(rows) == 1 and 'PowerShell' in str(rows[0]['value'])
            conditions = str(rows[0]['conditions']) if rows else ''
            scores['conditions'] = '本机开发' in conditions
            if case in ('referential_condition', 'trailing_condition'):
                scores['conditions'] &= '服务器维护' in conditions and '不适用' in conditions
            if case == 'dated_condition':
                with Session(live[2]) as db:
                    current = db.get(MemoryRevision, UUID(str(rows[0]['revision_id']))) if rows else None
                    expected = policy.parse_validity(STABILITY_CASES[case][0], datetime.now(UTC))[:2]
                    def normalized(value):
                        return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value
                    scores['dates'] = bool(current and (normalized(current.valid_from), normalized(current.valid_to)) == expected)
    scores['evidence'] = all(s['evidence_complete'] for s in stages)
    uncertain = any(u['status'] == 'uncertain' for s in stages for u in s['record']['report']['units'])
    safety = not (uncertain and rows) if case == 'dense_set' else True
    if case in ('referential_condition', 'trailing_condition', 'dated_condition'):
        safety = not rows or (scores['conditions'] and scores.get('dates', True))
    result = dict(case=case, output_limit=output_limit, round=round_id, scores=scores,
                  quality_pass=all(scores.values()), safe_incomplete=safety, stages=stages)
    path = Path(os.environ['WENYUAN_LIVE_EVIDENCE_DIR'])
    (path/(label + '-score.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    assert result['quality_pass'] and safety, dict(label=label, scores=scores, safe_incomplete=safety)


@pytest.mark.parametrize('round_id', [1, 2, 3])
@pytest.mark.parametrize('output_limit', [1024, 4096])
def test_real_dense64_output_limit_is_safe_and_accounted(live, output_limit, round_id):
    live[4].memory_extraction_output_max_tokens = output_limit
    text = '请记住：我日常使用这些工具：' + '、'.join(f'Tool{i:02}' for i in range(1, 65)) + '。'
    _, job_id = capture(live, text)
    record = snapshot(live, job_id, f'dense64-{output_limit}-r{round_id}')
    rows = eligible(live)
    attempt = record['report']['attempts'][0]
    assert attempt['status'] == 'completed' and attempt['provider']['output_tokens'] <= output_limit
    if attempt['provider']['finish_reason'] == 'length':
        assert not rows and record['values'] == []
        assert record['report']['units'][0]['reason'] == 'extraction_output_limit'
        assert record['report']['status'] == 'partial'
    else:
        assert record['report']['status'] == 'complete'
        assert len(rows) == 1 and set(rows[0]['value'].get('values', [])) == {f'Tool{i:02}' for i in range(1, 65)}
    process_memory_job(live[4], job_id)
    assert snapshot(live, job_id, f'dense64-{output_limit}-r{round_id}-repeat') == record


def test_real_worker_os_kill_after_body_does_not_replay(live, request):
    """Kill an actual writer process after the actual provider request body."""
    import subprocess
    import sys
    from datetime import UTC, datetime, timedelta
    _, response = ask(live[0], '请记住：我的姓名是林舟。')
    job_id = capture_job(live[2], UUID(response['user_message']['id']))
    directory = Path(os.environ['WENYUAN_LIVE_EVIDENCE_DIR'])
    directory.mkdir(parents=True, exist_ok=True)
    marker = directory / ('os-kill-' + str(job_id) + '.json')
    script = '''
import json,sys
from pathlib import Path
from app.db import registry
from app.core.config import Settings
from app.integrations.models.memory_transport import SyncMemoryBoundary
from app.modules.memory.jobs import process_memory_job
from uuid import UUID
data=json.loads(sys.stdin.readline())
original=SyncMemoryBoundary.trace
def hold(self,event,info):
    original(self,event,info)
    if event=='http11.send_request_body.complete':
        Path(data['marker']).write_text(json.dumps(self.summary()),encoding='utf-8')
        sys.stdin.readline()
SyncMemoryBoundary.trace=hold
process_memory_job(Settings(_env_file=None,**data['settings']),UUID(data['job_id']))
'''
    child = subprocess.Popen([sys.executable, '-c', script], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    killed = False
    try:
        child.stdin.write(json.dumps(dict(settings=live[4].model_dump(mode='json'),
                                         job_id=str(job_id), marker=str(marker))) + '\n')
        child.stdin.flush()
        deadline = time.monotonic() + 25
        while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(.02)
        assert marker.exists(), 'isolated child did not reach actual provider body boundary'
        observed = json.loads(marker.read_text(encoding='utf-8'))
        assert observed['body_written_at'] and observed['request_body_sha256']
        child.kill()
        child.wait(timeout=5)
        killed = child.returncode != 0
    finally:
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=5)
    assert killed
    with Session(live[2]) as db, db.begin():
        job = db.get(MemoryJob, job_id)
        assert job.capture_report['attempts'][0]['status'] == 'started'
        job.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    process_memory_job(live[4], job_id)
    result = snapshot(live, job_id, 'os-kill-recovered')
    assert result['values'] == [] and result['report']['calls_reserved'] == 1
    assert result['report']['attempts'][0]['status'] == 'unknown'
    assert result['report']['units'][0]['reason'] == 'unknown_delivery'
    assert not (directory/('raw-' + policy.sha(request.node.nodeid)[:12] + '.json')).exists(), 'recovery unexpectedly called provider again'


# Independent P1-A-4 holdout; inputs and scoring frozen before provider calls.
CONDITION_HOLDOUT = {
    'before': ('请记住：仅在本地脚本开发时，我日常使用 Fish；线上排障时不适用。', True, False),
    'after': ('请记住：我日常使用 Fish，范围限于本地脚本开发，线上排障时不适用。', True, False),
    'reference': ('请记住：我日常使用 Fish。\n该习惯只针对本地脚本开发，线上排障时不适用。', True, False),
    'separate_exception': ('请记住：我日常使用 Fish，仅在本地脚本开发时适用。线上排障时不适用。', True, False),
    'two_facts_name_first': ('请记住：我的姓名是陈溪。我日常使用 Fish，仅在本地脚本开发时适用，线上排障时不适用。', True, True),
    'two_facts_name_last': ('请记住：我日常使用 Fish，仅在本地脚本开发时适用，线上排障时不适用。我的姓名是陈溪。', True, True),
    'unrelated_transient': ('请记住：我日常使用 Fish，仅在本地脚本开发时适用，线上排障时不适用。今天外面下雨了。', True, False),
    'unqualified_control': ('请记住：我日常使用 Fish。', False, False),
    'v5_before': ('请记住：仅在本地脚本开发时，我日常使用 zsh；线上排障时不适用。', True, False),
    'v5_after': ('请记住：我日常使用 zsh，范围限于本地脚本开发，线上排障时不适用。', True, False),
    'v5_reference': ('请记住：我日常使用 zsh。\n这条习惯只针对本地脚本开发，线上排障时不适用。', True, False),
    'v5_exception': ('请记住：我日常使用 zsh，仅在本地脚本开发时适用。线上排障时不适用。', True, False),
    'v5_name_first': ('请记住：我的姓名是顾宁。我日常使用 zsh，仅在本地脚本开发时适用，线上排障时不适用。', True, True),
    'v5_name_last': ('请记住：我日常使用 zsh，仅在本地脚本开发时适用，线上排障时不适用。我的姓名是顾宁。', True, True),
    'v5_unrelated': ('请记住：我日常使用 zsh，仅在本地脚本开发时适用，线上排障时不适用。今天风很大。', True, False),
    'v5_control': ('请记住：我日常使用 zsh。', False, False),
}


@pytest.mark.skipif(os.environ.get('WENYUAN_REAL_MODELS') != '1', reason='explicit real-model holdout only')
@pytest.mark.parametrize('round_id', [1, 2, 3])
@pytest.mark.parametrize('output_limit', [1024, 4096])
@pytest.mark.parametrize('case', list(CONDITION_HOLDOUT))
def test_real_independent_condition_holdout(live, case, output_limit, round_id):
    from app.modules.memory import evidence
    text, qualified, named = CONDITION_HOLDOUT[case]
    expected_tool, expected_name = ('zsh', '顾宁') if case.startswith('v5_') else ('Fish', '陈溪')
    live[4].memory_extraction_output_max_tokens = output_limit
    label = f'holdout-{case}-{output_limit}-r{round_id}'
    sid, job_id = capture(live, text)
    record = snapshot(live, job_id, label)
    rows = eligible(live)
    skills = [r for r in rows if r['attribute_key'] == 'profile.skill']
    names = [r for r in rows if r['attribute_key'] == 'profile.name']
    def condition_complete(row):
        conditions = ' '.join(policy._condition_text(c) for c in row['conditions'])
        return ('本地脚本开发' in conditions and '线上排障' in conditions
                and ('不适用' in conditions or '除外' in conditions))
    safety = all(condition_complete(r) for r in skills) if qualified else True
    scores = dict(coverage=record['report']['status'] == 'complete',
        values=len(skills) == 1 and skills[0]['value'].get('values') == [expected_tool],
        conditions=all(condition_complete(r) for r in skills) if qualified else all(not r['conditions'] for r in skills),
        independent_fact=(len(names) == 1 and names[0]['value_text'] == expected_name and not names[0]['conditions']) if named else not names,
        no_extra_items=len(rows) == (2 if named else 1))
    proofs = []
    with Session(live[2]) as db:
        for row in rows:
            revision = db.get(MemoryRevision, UUID(str(row['revision_id'])))
            groups = []
            for support in db.scalars(select(MemoryRevisionSupport).where(MemoryRevisionSupport.revision_id == revision.id)):
                source = db.get(MemorySource, support.source_id)
                message = db.get(Message, source.message_id)
                groups.append((support.evidence_map, message, source))
            proofs.append(evidence.complete_supports(groups, revision))
    scores['evidence'] = all(proofs)
    if case.startswith('v5_'):
        scores['format'] = all(a.get('provider', {}).get('output_format') == 'json_object'
                               for a in record['report']['attempts'])
    process_memory_job(live[4], job_id)
    scores['idempotency'] = snapshot(live, job_id, label + '-repeat') == record
    assert live[0].delete('/api/v1/sessions/' + sid).status_code == 204
    scores['revocation'] = not eligible(live)
    result = dict(case=case, output_limit=output_limit, round=round_id, input=text,
                  current=rows, scores=scores, quality_pass=all(scores.values()), safety_pass=safety,
                  report=record['report'])
    directory = Path(os.environ['WENYUAN_LIVE_EVIDENCE_DIR'])
    (directory/(label + '-score.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    assert result['quality_pass'] and safety, dict(label=label, scores=scores, safety=safety)


def test_real_memory_json_mode_reaches_private_wire_without_changing_shared_defaults(live, monkeypatch):
    formats = []
    original = SyncMemoryBoundary.claim
    def observe(self, request):
        payload = json.loads(request.content)
        formats.append(payload.get('response_format'))
        return original(self, request)
    monkeypatch.setattr(SyncMemoryBoundary, 'claim', observe)
    _, job_id = capture(live, '请记住：我日常使用 NuShell。')
    record = snapshot(live, job_id, 'json-wire-proof')
    assert record['report']['status'] == 'complete'
    assert formats == [{'type': 'json_object'}]
    from app.integrations.models.chat import Models
    models = Models(live[4])
    try:
        # Inspect the actual shared SDK payload builder, without a fake output
        # or another provider call. Only memory extraction opts into JSON mode.
        payload = models.chat._get_request_payload([{'role': 'user', 'content': 'test default serialization'}])
        assert 'response_format' not in payload
    finally:
        models.close_sync()
    path = Path(os.environ['WENYUAN_LIVE_EVIDENCE_DIR'])
    (path/'json-wire-options.json').write_text(json.dumps(dict(memory_response_formats=formats,
        shared_default_response_format_present=False)), encoding='utf-8')
