from support.parsing import world, prepare, tick, archive


def reviewed(world, text='退货规则：商品签收后七天内可申请退货，请保留包装与购买凭证。', mapped=True):
    from io import BytesIO
    from zipfile import ZipFile
    doc, step, provider, runner = prepare(world)
    provider.result = archive(text=text)
    if not mapped:
        output=BytesIO()
        with ZipFile(output,'w') as zipped: zipped.writestr('full.md',text)
        provider.result=output.getvalue()
    provider.states=['done']
    tick(world,step,runner); tick(world,step,runner)
    world[4].embedding_model_max_input_bytes=8192
    page=world[0].get('/api/v1/documents/'+doc['id']+'/chunks').json()
    return doc,page,page['items'][0]


def check(world, chunk):
    response=world[0].post('/api/v1/chunks/'+chunk['id']+'/check',json={
        'revision_id':chunk['revision_id'],'expected_edit_version':chunk['edit_version']})
    assert response.status_code==200,response.text
    return response.json()


def confirmation(row, accept=False):
    return dict(revision_id=row['chunk']['revision_id'],expected_edit_version=row['chunk']['edit_version'],check_id=row['check']['id'],
        accepted_warning_codes=[issue['code'] for issue in row['check']['checks'] if issue['severity']=='warning'] if accept else [])


def save(world, chunk, text):
    return world[0].post('/api/v1/chunks/'+chunk['id']+'/revisions',json={
        'expected_revision_id':chunk['revision_id'],'expected_edit_version':chunk['edit_version'],'content':text})
