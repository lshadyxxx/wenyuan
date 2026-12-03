from support.parsing import world, prepare, tick


def completed(world):
    doc,step,provider,runner = prepare(world)
    provider.states = ['done']
    tick(world,step,runner); tick(world,step,runner)
    return doc,provider,runner


def request_rebuild(world,doc,chunking=None):
    url='/api/v1/documents/'+doc['id']
    payload={'chunking':chunking or {'child_size':128}}
    preview=world[0].post(url+'/processing/preview',json=payload)
    assert preview.status_code==200,preview.text
    response=world[0].post(url+'/processing/rebuild',json={**payload,'preview_token':preview.json()['preview_token']})
    assert response.status_code==202,response.text
    return url,response.json()
