import asyncio
import json

import httpx
import pytest

from app.core.config import Settings
from app.integrations.models.chat import Models


@pytest.mark.parametrize('protocol', ['dashscope-rerank', 'cohere-rerank', None],
    ids=['dashscope', 'cohere', 'default-cohere'])
def test_rerank_provider_contract(monkeypatch, protocol):
    settings = Settings(_env_file=None, chat_model_name='chat', chat_model_api_key='test',
        **({'rerank_model_protocol': protocol} if protocol else {}),
        rerank_model_base_url='https://rerank.example/api/v1/',
        rerank_model_name='qwen3.7-text-rerank', rerank_model_api_key='test')
    requests = []

    def respond(request):
        requests.append(request)
        body = {'results': [{'index': 1, 'relevance_score': .99},
            {'index': 0, 'relevance_score': .01}]}
        native = 'input' in json.loads(request.content)
        return httpx.Response(200, json={'output': body} if native else body)

    async def run():
        models = Models(settings)
        client = httpx.AsyncClient
        monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs:
            client(transport=httpx.MockTransport(respond), **kwargs))
        try:
            records = [{'text': 'Water plants.'}, {'text': 'EQ-003 allows 0.50 C error.'}]
            ranked = await models.rerank('EQ-003 error?', records)
            assert ranked == [records[1], records[0]]
            assert ranked[0]['rerank_rank'] == 1
            assert ranked[0]['rerank_score'] == .99
            assert ranked[0]['rerank_provider_config_hash']
            assert ranked[1]['rerank_rank'] == 2
            assert ranked[1]['rerank_score'] == .01
            inputs = {'query': 'EQ-003 error?', 'documents': [r['text'] for r in records]}
            if protocol == 'dashscope-rerank':
                assert requests[0].url.path == '/api/v1/services/rerank/text-rerank/text-rerank'
                assert json.loads(requests[0].content) == {'model': 'qwen3.7-text-rerank', 'input': inputs}
            else:
                assert requests[0].url.path == '/api/v1/rerank'
                assert json.loads(requests[0].content) == {
                    'model': 'qwen3.7-text-rerank', **inputs, 'return_documents': False}
        finally:
            await models.close()

    asyncio.run(run())
