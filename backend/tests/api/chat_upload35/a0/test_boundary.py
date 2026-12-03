from uuid import uuid4
from support.qa import world


def test_disabled_attachments_have_explicit_503_and_exported_contract(world):
    client=world[0]
    sid=client.post('/api/v1/sessions',json={}).json()['id']
    aid=str(uuid4())
    response=client.get(f'/api/v1/sessions/{sid}/attachments')
    assert response.status_code==503 and response.json()['code']=='attachments_not_ready'
    response=client.post(f'/api/v1/sessions/{sid}/questions',json=dict(request_id=str(uuid4()),question='read',knowledge_base_ids=[],attachment_ids=[aid]))
    assert response.status_code==503 and response.json()['code']=='attachments_not_ready'
    assert client.get(f'/api/v1/sessions/{sid}/messages').json()['items']==[]
    paths=client.get('/openapi.json').json()['paths']
    assert paths['/api/v1/sessions/{sid}/attachments']['post']['responses']['202']
    assert paths['/api/v1/runs/{rid}/context']['get']['responses']['200']
