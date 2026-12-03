from support.parsing import archive, prepare, tick, task
from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
from zipfile import ZipFile
import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from app.modules.chunks.models import Chunk, DraftSet
from app.modules.ingestion.models import ParsingArtifact, ParsingAttempt
from app.modules.tasks.models import TaskStep
from app.integrations.mineru import MinerUClient
from app.core.parsing_errors import ParserError
from app.processing.normalization.result import validate_result
from app.modules.tasks.durable import claim_step
from support.documents import world


def test_real_drafts_are_persisted_unconfirmed_and_duplicate_delivery_is_fenced(world):
    doc,step,provider,runner = prepare(world)
    tick(world,step,runner)
    assert task(world,doc)['status'] == 'waiting_parser'
    # Stale broker deliveries must not jump ahead of a delayed database event.
    assert claim_step(world[2],step,'duplicate',60) is None
    tick(world,step,runner)
    tick(world,step,runner)
    assert task(world,doc)['status'] == 'awaiting_review'
    assert provider.creates == provider.uploads == provider.downloads == 1
    assert claim_step(world[2],step,'duplicate',60) is None
    page = world[0].get('/api/v1/documents/'+doc['id']+'/chunks').json()
    assert page['total'] == 1 and page['items'][0]['content'].startswith('退货规则')
    assert page['items'][0]['source_locations'][0]['page'] == 1
    assert page['items'][0]['searchable'] is False
    with Session(world[2]) as session:
        chunks = session.scalars(select(Chunk)).all()
        assert all(c.confirmed_revision_id is None and c.active_revision_id is None for c in chunks)
        assert len(session.scalars(select(DraftSet)).all()) == 1
    details = world[0].get('/api/v1/documents/'+doc['id']+'/parsing')
    assert details.status_code == 200
    assert 'secret' not in details.text and 'upload_url' not in details.text and 'object_key' not in details.text
    raw = next(a for a in details.json()['artifacts'] if a['kind']=='zip')
    result = world[0].get('/api/v1/documents/'+doc['id']+'/artifacts/'+raw['id'])
    assert result.content == provider.result


def test_timeout_continue_reuses_remote_task_and_records_wait_windows(world):
    doc,step,provider,runner = prepare(world)
    tick(world,step,runner)
    with Session(world[2]) as session,session.begin():
        session.execute(update(ParsingAttempt).values(wait_deadline=datetime.now(UTC)-timedelta(seconds=1)))
    tick(world,step,runner)
    assert task(world,doc)['status']=='waiting_timeout'
    assert world[0].post('/api/v1/documents/'+doc['id']+'/parsing/continue').status_code==200
    provider.states=['done']
    tick(world,step,runner)
    assert task(world,doc)['status']=='awaiting_review'
    assert provider.creates==provider.uploads==1
    with Session(world[2]) as session:
        attempt=session.scalar(select(ParsingAttempt))
        assert len(attempt.wait_windows)==2 and attempt.wait_started_at is not None


@pytest.mark.parametrize('phase',['create','upload'])
def test_uncertain_remote_outcome_never_blindly_repeats_upload(world,phase):
    doc,step,provider,runner=prepare(world)
    provider.create_error=phase=='create';provider.upload_error=phase=='upload'
    tick(world,step,runner)
    assert task(world,doc)['status']=='needs_attention'
    assert claim_step(world[2],step,'duplicate',60) is None
    assert world[0].post('/api/v1/documents/'+doc['id']+'/parsing/retry').status_code==409
    if phase=='upload':
        provider.states=['done']
        assert world[0].post('/api/v1/documents/'+doc['id']+'/parsing/continue').status_code==200
        tick(world,step,runner)
        assert task(world,doc)['status']=='awaiting_review'
    else:
        assert world[0].post('/api/v1/documents/'+doc['id']+'/parsing/continue').status_code==409
    assert provider.creates==1 and provider.uploads==(phase=='upload')


def test_safe_network_retries_keep_provider_association(world):
    doc,step,provider,runner=prepare(world)
    tick(world,step,runner);provider.poll_error=True
    for _ in range(4):
        tick(world,step,runner)
    assert task(world,doc)['status']=='failed'
    provider.poll_error=False;provider.states=['done']
    assert world[0].post('/api/v1/documents/'+doc['id']+'/parsing/retry').status_code==200
    tick(world,step,runner)
    assert task(world,doc)['status']=='awaiting_review'
    assert provider.creates==provider.uploads==1


def test_missing_page_mapping_is_warning_not_fake_location(world):
    doc,step,provider,runner=prepare(world)
    output=BytesIO()
    with ZipFile(output,'w') as z:z.writestr('full.md','没有可靠页码的真实解析正文')
    provider.result=output.getvalue();provider.states=['done']
    tick(world,step,runner);tick(world,step,runner)
    assert task(world,doc)['status']=='awaiting_review'
    page=world[0].get('/api/v1/documents/'+doc['id']+'/chunks').json()
    assert page['items'][0]['source_locations']==[]
    assert 'source_page_not_reliably_mapped' in page['warnings']
    assert task(world,doc)['parsed_pages'] is None


def test_late_worker_cannot_publish_after_lease_expires(world):
    doc,step,provider,runner=prepare(world)
    tick(world,step,runner);provider.states=['done']
    original=provider.download
    def download(url):
        data=original(url)
        with Session(world[2]) as session,session.begin():
            session.execute(update(TaskStep).where(TaskStep.id==step).values(lease_until=datetime.now(UTC)-timedelta(seconds=1)))
        return data
    provider.download=download
    tick(world,step,runner)
    with Session(world[2]) as session:
        assert not session.scalar(select(DraftSet.id))


@pytest.mark.parametrize('extra,code',[({'../escape.txt':b'bad'},'invalid_artifact_path'),({'/absolute':b'bad'},'invalid_artifact_path')])
def test_archive_rejects_unsafe_paths(world,extra,code):
    with pytest.raises(ParserError) as caught:validate_result(archive(extra=extra),1,world[4])
    assert caught.value.code==code


def test_invalid_pages_block_and_unreadable_images_warn(world):
    with pytest.raises(ParserError) as caught:validate_result(archive(page=1),1,world[4])
    assert caught.value.code=='invalid_source_page'
    parsed=validate_result(archive(extra={'images/bad.png':b'not-image'}),1,world[4])
    assert 'unreadable_images' in parsed['warnings']
    world[4].parser_max_expanded_bytes=1
    with pytest.raises(ParserError) as caught:validate_result(archive(),1,world[4])
    assert caught.value.code=='archive_budget_exceeded'


def test_provider_protocol_preserves_mode_and_validates_document_identity(world,monkeypatch):
    client=MinerUClient(world[4]);calls=[]
    def response(method,path,payload=None):
        calls.append((method,path,payload))
        return {'batch_id':'batch','file_urls':['https://example.test/upload']} if method=='POST' else {'extract_result':[{'state':'done','data_id':'wrong','file_name':'x.pdf'}]}
    monkeypatch.setattr(client,'_json',response)
    assert client.create('stable-id','x.pdf','pipeline')[0]=='batch'
    assert calls[0][2]['model_version']=='pipeline' and calls[0][2]['files'][0]['data_id']=='stable-id'
    with pytest.raises(ParserError) as caught:client.poll('batch','stable-id','x.pdf')
    assert caught.value.code=='provider_document_mismatch'


def test_artifact_retry_reuses_saved_zip_and_same_bytes_have_distinct_keys(world):
    doc,step,provider,runner=prepare(world)
    provider.states=['done']
    provider.result=archive(extra={'a.json':b'{}','b.json':b'{}'})
    tick(world,step,runner)
    store=world[1]
    store.fail_at=store.put_count+2  # ZIP is durable; extraction persistence then fails.
    tick(world,step,runner)
    assert task(world,doc)['status']=='waiting_parser'
    tick(world,step,runner)
    assert task(world,doc)['status']=='awaiting_review'
    assert provider.downloads==provider.creates==provider.uploads==1
    with Session(world[2]) as session:
        artifacts=session.scalars(select(ParsingArtifact)).all()
        assert len({a.object_key for a in artifacts})==len(artifacts)
        attempt=session.scalar(select(ParsingAttempt))
        assert attempt.config_snapshot['parser_runtime']['adapter_version']=='mineru-cloud-v2'
        assert 'secret-test' not in json.dumps(attempt.config_snapshot)


def test_draft_pagination_preserves_parent_and_revision_ids(world):
    doc,step,provider,runner=prepare(world)
    provider.states=['done']
    provider.result=archive(text='退货政策。'*250)
    tick(world,step,runner);tick(world,step,runner)
    url='/api/v1/documents/'+doc['id']+'/chunks'
    first=world[0].get(url+'?limit=1').json()
    second=world[0].get(url+'?limit=1&offset=1').json()
    assert first['total']>1 and len(first['items'])==len(second['items'])==1
    assert first['items'][0]['seq']<second['items'][0]['seq']
    assert first['items'][0]['parent_id']==first['parents'][0]['id']
    assert world[0].get(url+'?limit=1').json()['items']==first['items']
    assert world[0].get(url+'?limit=101').status_code==422


def test_upload_dns_failure_is_actionable_and_does_not_leak_signed_url(world, monkeypatch, caplog):
    import socket
    from app.integrations.mineru import public_error_message
    def unavailable(*args, **kwargs):
        raise socket.gaierror(-5, 'secret-signature private-token')
    monkeypatch.setattr(socket, 'getaddrinfo', unavailable)
    with pytest.raises(ParserError) as caught:
        MinerUClient(world[4]).upload('https://upload.example/file?signature=private-token', b'PDF')
    assert caught.value.code == 'provider_dns_error'
    assert caught.value.retryable is True
    assert 'DNS' in public_error_message(caught.value.code)
    assert 'provider_dns_error' in caplog.text
    assert 'private-token' not in caplog.text + str(caught.value)
    assert 'secret-signature' not in caplog.text + str(caught.value)


def test_explicit_upload_recovery_checks_remote_and_reuses_the_same_task(world):
    doc, step, provider, runner = prepare(world)
    provider.upload_error = True
    tick(world, step, runner)
    assert task(world, doc)['error_code'] == 'upload_outcome_unknown'
    provider.upload_error = False
    provider.states = ['waiting-file', 'done']
    with Session(world[2]) as session, session.begin():
        attempt = session.scalar(select(ParsingAttempt))
        attempt.upload_url = 'https://example.test/upload?Expires=4102444800&Signature=hidden'
    url = '/api/v1/documents/' + doc['id'] + '/parsing/recover-upload'
    response = world[0].post(url)
    assert response.status_code == 200, response.text
    # Double clicks must not enqueue a second upload.
    assert world[0].post(url).status_code == 200
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'waiting_parser'
    assert provider.creates == 1 and provider.uploads == 2 and provider.polls == 1
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'awaiting_review'
    assert provider.creates == 1 and provider.uploads == 2


@pytest.mark.parametrize('remote_state', ['running', 'done', 'pending'])
def test_upload_recovery_does_not_send_when_remote_is_not_waiting_file(world, remote_state):
    doc, step, provider, runner = prepare(world)
    provider.upload_error = True
    tick(world, step, runner)
    provider.upload_error = False
    provider.states = [remote_state]
    response = world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/recover-upload')
    assert response.status_code == 200
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'waiting_parser'
    assert provider.uploads == 1 and provider.creates == 1


@pytest.mark.parametrize('link', [
    'https://example.test/upload?Expires=1&Signature=hidden',
    'https://example.test/upload?unknown=hidden',
])
def test_upload_recovery_stops_when_original_signed_link_is_not_valid(world, link):
    doc, step, provider, runner = prepare(world)
    provider.upload_error = True
    tick(world, step, runner)
    provider.states = ['waiting-file']
    with Session(world[2]) as session, session.begin():
        session.scalar(select(ParsingAttempt)).upload_url = link
    response = world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/recover-upload')
    assert response.status_code == 200
    tick(world, step, runner)
    result = task(world, doc)
    assert result['error_code'] == 'upload_link_expired'
    assert provider.uploads == provider.creates == 1
    assert 'hidden' not in json.dumps(result)


def test_upload_recovery_rechecks_remote_after_a_transient_query_failure(world):
    doc, step, provider, runner = prepare(world)
    provider.upload_error = True
    tick(world, step, runner)
    provider.upload_error = False
    provider.poll_error = True
    assert world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/recover-upload').status_code == 200
    tick(world, step, runner)
    assert provider.uploads == provider.creates == 1
    provider.poll_error = False
    provider.states = ['done']
    tick(world, step, runner)
    assert provider.uploads == provider.creates == 1
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'awaiting_review'


def test_upload_recovery_rejects_attempt_without_remote_association(world):
    doc, step, provider, runner = prepare(world)
    provider.create_error = True
    tick(world, step, runner)
    response = world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/recover-upload')
    assert response.status_code == 409
    assert provider.creates == 1 and provider.uploads == 0


def test_upload_tls_failure_has_a_distinct_safe_error(world, monkeypatch, caplog):
    import urllib3
    monkeypatch.setattr('socket.getaddrinfo', lambda *a, **k: [(2, 1, 6, '', ('1.1.1.1', 443))])
    def fail_tls(*args, **kwargs):
        raise urllib3.exceptions.SSLError('private-signed-url-token')
    monkeypatch.setattr(urllib3.HTTPSConnectionPool, 'urlopen', fail_tls)
    with pytest.raises(ParserError) as caught:
        MinerUClient(world[4]).upload('https://upload.example/private?signature=private-signed-url-token', b'PDF')
    assert caught.value.code == 'provider_tls_error'
    assert caught.value.retryable is False
    assert 'private-signed-url-token' not in caplog.text + str(caught.value)


def test_upload_timeout_has_a_distinct_safe_error(world, monkeypatch):
    import urllib3
    monkeypatch.setattr('socket.getaddrinfo', lambda *a, **k: [(2, 1, 6, '', ('1.1.1.1', 443))])
    def timeout(*args, **kwargs):
        raise urllib3.exceptions.ReadTimeoutError(None, '/signed?token=private', 'read timed out')
    monkeypatch.setattr(urllib3.HTTPSConnectionPool, 'urlopen', timeout)
    with pytest.raises(ParserError) as caught:
        MinerUClient(world[4]).upload('https://upload.example/private?signature=private', b'PDF')
    assert caught.value.code == 'provider_timeout'
    assert caught.value.retryable is True
    assert 'private' not in str(caught.value)


@pytest.mark.parametrize('remote_error', ['provider_parse_failed', 'provider_document_mismatch'])
def test_upload_recovery_never_sends_after_remote_failure_or_mismatch(world, remote_error):
    doc, step, provider, runner = prepare(world)
    provider.upload_error = True
    tick(world, step, runner)
    provider.upload_error = False
    def poll(*args):
        provider.polls += 1
        if remote_error == 'provider_parse_failed':
            return {'state': 'failed'}
        raise ParserError(remote_error, '文件身份不匹配')
    provider.poll = poll
    assert world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/recover-upload').status_code == 200
    tick(world, step, runner)
    assert task(world, doc)['error_code'] == remote_error
    assert provider.creates == provider.uploads == provider.polls == 1


def test_upload_recovery_unknown_result_pauses_again_without_automatic_put(world):
    doc, step, provider, runner = prepare(world)
    provider.upload_error = True
    tick(world, step, runner)
    provider.states = ['waiting-file']
    with Session(world[2]) as session, session.begin():
        session.scalar(select(ParsingAttempt)).upload_url = 'https://example.test/upload?Expires=4102444800&Signature=hidden'
    url = '/api/v1/documents/' + doc['id'] + '/parsing/recover-upload'
    assert world[0].post(url).status_code == 200
    tick(world, step, runner)
    result = task(world, doc)
    assert result['status'] == 'needs_attention' and result['error_code'] == 'upload_outcome_unknown'
    assert claim_step(world[2], step, 'automatic-redelivery', 60) is None
    assert provider.creates == 1 and provider.uploads == 2 and provider.polls == 1
