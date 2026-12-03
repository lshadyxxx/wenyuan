"""Disposable real HTTP/PG browser acceptance; model/counting are controlled fixtures.

Run from backend with QA_ACCEPTANCE_DATABASE_URL pointing at the disposable local
qa_fixture database. Never start production services or read deployment secrets.
"""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

import uvicorn
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from app.core.config import Settings
from app.db import registry
from app.db.base import Base
from app.main import create_app
from app.modules.qa.executor import Execution, Executor
from api.chat_context.context_support import ContextStore
from support.qa import FakeModels
from qa_routing.planning_fixtures import concept


class BrowserModel(FakeModels):
    async def invoke(self, messages, **kwargs):
        facts = json.loads(messages[-1]['content'])['facts']
        proposal = concept()
        task = proposal['tasks'][0]
        task.update(target=facts['original_question'], standalone_question=facts['original_question'], constraints=[])
        task['input_refs'] = []
        selected = [key for key, value in facts['source_catalog'].items() if value['kind'] == 'selected_attachment']
        task['evidence']['allowed_source_refs'] = []
        if len(selected) > 1:
            task.update(action='transform', input_refs=[])
            task['evidence']['basis'] = 'input_bound'
        else:
            task['evidence']['basis'] = 'required'
        return json.dumps(proposal)

    async def stream(self, messages, **kwargs):
        self.generated += 1
        yield '你好！这是隔离模型夹具回复，不是生产供应商验收。'


def main():
    url = make_url(os.environ['QA_ACCEPTANCE_DATABASE_URL'])
    if url.host != '127.0.0.1' or url.port != 55439 or url.database != 'qa_fixture':
        raise ValueError('Only the explicitly disposable local qa_fixture database is allowed')
    schema = 'qa_core_browser_' + uuid4().hex
    admin = create_engine(url)
    with admin.begin() as connection:
        connection.execute(text('CREATE SCHEMA ' + schema))
    scoped = url.update_query_dict({'options': '-csearch_path=' + schema})
    engine = create_engine(scoped)
    try:
        Base.metadata.create_all(engine)
        settings = Settings(_env_file=None, database_url=scoped.render_as_string(hide_password=False),
            auth_bootstrap_username='testadmin', auth_bootstrap_password='test-initial-password-only',
            qa_routing_policy='foundation_v1', qa_executor_enabled=False,
            attachment_enabled=True, outbox_dispatch_enabled=False, indexing_enabled=False,
            chat_model_base_url='https://controlled.invalid/v1', chat_model_name='fixture-not-production',
            chat_model_api_key='fixture-only', embedding_model_base_url='', embedding_model_name='',
            embedding_model_api_key='', milvus_uri='', redis_url='redis://127.0.0.1:1/0',
            mineru_base_url='https://fixture.invalid', mineru_api_key='fixture-only')
        app = create_app(settings)
        lifespan = app.router.lifespan_context
        @asynccontextmanager
        async def acceptance(application):
            async with lifespan(application):
                application.state.object_store.close()
                store = ContextStore(); application.state.object_store = store
                settings.qa_executor_enabled = True
                executor = Executor(application.state.session_factory, settings)
                stopping = asyncio.Event()
                async def loop():
                    while not stopping.is_set():
                        claim = await executor.claim()
                        if claim:
                            model = BrowserModel(); model.settings = settings
                            await Execution(executor.factory, settings, claim[0], executor.owner,
                                claim[1], models=model, search=lambda *args: []).run()
                        else:
                            await asyncio.sleep(.05)
                task = asyncio.create_task(loop())
                print(json.dumps(dict(scope='isolated real HTTP/PostgreSQL; controlled models and counter',
                    schema=schema, port=8009)), flush=True)
                try:
                    yield
                finally:
                    stopping.set(); task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        app.router.lifespan_context = acceptance
        server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=8009, log_level='warning'))
        asyncio.run(server.serve(), loop_factory=asyncio.SelectorEventLoop)
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text('DROP SCHEMA ' + schema + ' CASCADE'))
        admin.dispose()


if __name__ == '__main__':
    main()
