"""Explicit credentials in isolated test databases; no production auth bypass."""
BOOTSTRAP_PASSWORD = 'test-initial-password-only'
PASSWORD = 'test-changed-password-only'


def login_admin(client):
    response = client.post('/api/v1/auth/login', json={'username': 'testadmin', 'password': PASSWORD})
    if response.status_code == 401:
        response = client.post('/api/v1/auth/login', json={'username': 'testadmin', 'password': BOOTSTRAP_PASSWORD})
    assert response.status_code == 200, response.text
    auth = response.json()
    client.headers['X-CSRF-Token'] = auth['csrf_token']
    if auth['account']['must_change_password']:
        response = client.post('/api/v1/auth/password', json={'current_password': BOOTSTRAP_PASSWORD, 'password': PASSWORD})
        assert response.status_code == 200, response.text
        client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return response.json()['account']
