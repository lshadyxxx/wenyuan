from support.documents import world


def kb_url(world):
    return '/api/v1/knowledge-bases/' + world[3]


def delete_kb(world, token=None):
    client = world[0]
    token = token or client.get(kb_url(world) + '/deletion-preview').json()['preview_token']
    return client.request('DELETE', kb_url(world), json={'preview_token': token})
