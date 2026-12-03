from support.parsing import world


def timeline(world, doc, query=''):
    response = world[0].get('/api/v1/tasks/' + doc['task']['id'] + '/timeline' + query)
    assert response.status_code == 200, response.text
    return response.json()
