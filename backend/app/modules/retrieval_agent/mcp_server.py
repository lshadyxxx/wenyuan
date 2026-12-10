"""Authenticated, read-only retrieval surface using the official MCP SDK."""
import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
import hmac
import time
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel
from sqlalchemy import func, select

from app.core.identity import SHARED_WORKSPACE_ID
from app.integrations.models.chat import Models
from app.modules.accounts.models import Account
from app.modules.capabilities.models import CapabilityCall
from app.modules.capabilities.registry import fingerprint
from app.modules.documents.models import Document
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.qa.service import validate_scope
from app.modules.retrieval_agent.contracts import RetrievalDeps, RetrievalRequest
from app.modules.retrieval_agent.graph import run_retrieval
from app.modules.telemetry.context import TraceScope, bind_trace
from app.modules.telemetry.sink import AsyncSpanSink, content_store


class SearchResult(BaseModel):
    standalone_question: str
    subqueries: list[dict]
    items: list[dict]
    insufficient: list[str]
    notices: list[str]


class RetrievalMcp:
    def __init__(self, application, settings):
        self.application, self.settings = application, settings
        self.active = 0
        server = MCPServer('Wenyuan knowledge retrieval')
        readonly = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)

        @server.tool(annotations=readonly, structured_output=True)
        async def kb_list() -> list[dict]:
            return await self.invoke('kb_list', {}, self.list_bases)

        @server.tool(annotations=readonly, structured_output=True)
        async def kb_search(query: str, kb_ids: list[str], top_k: int = 10) -> SearchResult:
            result = await self.invoke('kb_search', dict(query=query, kb_ids=kb_ids, top_k=top_k),
                lambda: self.search(query, kb_ids, top_k))
            return SearchResult.model_validate(result)

        self.transport = server.streamable_http_app(streamable_http_path='/mcp',
            json_response=True, stateless_http=True, host='0.0.0.0')

    async def account(self):
        async with self.application.state.session_factory() as db:
            account = await db.scalar(select(Account).where(Account.username == self.settings.wenyuan_mcp_account))
            if account is None or not account.enabled or account.must_change_password:
                raise PermissionError('mcp_account_unavailable')
            return account.id

    async def invoke(self, tool, args, operation):
        account_id = await self.account()
        status, code, result = 'ran', None, None
        started = datetime.now(UTC)
        if self.active >= self.settings.wenyuan_mcp_max_concurrency:
            status, code = 'denied', 'busy'
        else:
            self.active += 1
            try:
                # MCP calls belong to no run: trace_id stays empty, the authenticated account is kept.
                with bind_trace(TraceScope(trace_id=None, account_id=account_id,
                        sink=AsyncSpanSink(self.application.state.session_factory,
                            content_store(self.settings), self.settings))):
                    result = await asyncio.wait_for(operation(), self.settings.qa_total_timeout_seconds)
                await self.account()
            except Exception as error:
                status = 'failed'
                code = 'invalid_arg' if isinstance(error, ValueError) else 'account_unavailable' if isinstance(error, PermissionError) else 'retrieval_unavailable'
            finally:
                self.active -= 1
        async with self.application.state.session_factory() as db, db.begin():
            db.add(CapabilityCall(id=uuid4(), entry_id=uuid5(NAMESPACE_URL, 'wenyuan:mcp:' + tool), account_id=account_id,
                args_fingerprint=fingerprint({'tool': tool, 'args': args}), status=status,
                result_kind='kb' if status == 'ran' else 'error', result_ref=str(uuid4()),
                result_sha256=fingerprint(result), started_at=started, finished_at=datetime.now(UTC), error_code=code))
        if code:
            raise ValueError(code)
        return result

    async def list_bases(self):
        async with self.application.state.session_factory() as db:
            rows = (await db.execute(select(KnowledgeBase.id, KnowledgeBase.name, KnowledgeBase.description,
                func.count(Document.id).label('document_count')).outerjoin(Document,
                    (Document.knowledge_base_id == KnowledgeBase.id) & Document.deleted_at.is_(None)).where(
                    KnowledgeBase.workspace_id == SHARED_WORKSPACE_ID, KnowledgeBase.deleted_at.is_(None))
                .group_by(KnowledgeBase.id, KnowledgeBase.name, KnowledgeBase.description))).all()
            return [dict(id=str(row.id), name=row.name, description=row.description,
                document_count=row.document_count) for row in rows]

    async def search(self, query, kb_ids, top_k):
        if not query.strip() or len(query) > 4000 or not kb_ids or len(kb_ids) > 100 or not 1 <= top_k <= 20:
            raise ValueError('invalid_arg')
        ids = sorted({str(UUID(value)) for value in kb_ids})
        async with self.application.state.session_factory() as db:
            await validate_scope(db, ids)
        models = Models(self.settings)
        try:
            pack = await run_retrieval(RetrievalRequest(question=query, kb_ids=ids, purpose='mcp',
                deadline=time.monotonic() + self.settings.qa_total_timeout_seconds), mode='evidence',
                deps=RetrievalDeps(self.settings, models, self.application.state.session_factory))
        finally:
            await models.close()
        public = {'key', 'text', 'document_title', 'knowledge_base_name', 'locator', 'strips',
            'subquery_ids', 'rrf_score', 'rerank_score'}
        return dict(standalone_question=pack.standalone_question, subqueries=pack.subqueries,
            items=[{key: value for key, value in item.items() if key in public} for item in pack.items[:top_k]],
            insufficient=pack.insufficient, notices=pack.notices)

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http':
            headers = dict(scope.get('headers', []))
            expected = ('Bearer ' + self.settings.wenyuan_mcp_token).encode()
            authorized = hmac.compare_digest(headers.get(b'authorization', b''), expected)
            if authorized:
                try:
                    await self.account()
                except PermissionError:
                    authorized = False
            if not authorized:
                await send({'type': 'http.response.start', 'status': 401, 'headers': []})
                await send({'type': 'http.response.body', 'body': b'Unauthorized'})
                return
        await self.transport(scope, receive, send)

    @asynccontextmanager
    async def lifespan(self):
        async with self.transport.router.lifespan_context(self.transport):
            yield
