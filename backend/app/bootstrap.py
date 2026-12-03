from app.db import registry  # Register all mapped tables before startup.
import asyncio
import logging
from contextlib import asynccontextmanager, AsyncExitStack

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.router import router as api_router
from app.modules.chunks.preview import PreviewRunner
from app.core.errors import ApiError
from app.api.exception_handlers import ErrorResponse, handle_api_error, handle_http_error, handle_unexpected_error, handle_validation_error
from app.api.middleware import UploadBodyLimit, add_request_id
from app.integrations.minio import MinioObjectStore
from app.modules.tasks.durable import Dispatcher
from app.modules.qa.executor import Executor
from app.core.config import Settings
from app.worker.celery_app import create_celery_app
from app.worker.delivery import CeleryPublisher


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        engine = create_async_engine(app_settings.database_url, pool_pre_ping=True)
        journal_engine = None
        session_info = {}
        if engine.dialect.name == 'postgresql' and app_settings.memory_enabled:
            journal_engine = create_async_engine(
                app_settings.database_url, pool_pre_ping=True,
                pool_size=app_settings.memory_journal_pool_size, max_overflow=0,
                pool_timeout=app_settings.memory_journal_pool_timeout_ms / 1000,
            )
            session_info['memory_journal_factory'] = async_sessionmaker(
                journal_engine, expire_on_commit=False,
            )
        application.state.session_factory = async_sessionmaker(
            engine, expire_on_commit=False, info=session_info,
        )
        from app.modules.accounts.passwords import hash_password
        from app.modules.accounts.service import bootstrap
        application.state.password_slots = asyncio.Semaphore(2)
        async def hasher(value):
            async with application.state.password_slots:
                return await asyncio.to_thread(hash_password, value)
        try:
            await bootstrap(application.state.session_factory, app_settings, hasher)
            application.state.dummy_password_hash = await hasher('dummy-credential-never-used')
            from app.modules.capabilities.registry import CapabilityRegistry
            async with application.state.session_factory() as db, db.begin():
                await CapabilityRegistry(app_settings).scan(db)
            if app_settings.qa_executor_enabled and app_settings.qa_routing_policy == 'foundation_v1':
                from app.integrations.models.chat import Models
                probe = Models(app_settings)
                try:
                    application.state.skill_model_tools_supported = await probe.supports_native_tools()
                finally:
                    await probe.close()
        except BaseException:
            if journal_engine is not None:
                await journal_engine.dispose()
            await engine.dispose()
            raise
        application.state.preview_runner = PreviewRunner(app_settings.preview_concurrency, app_settings.preview_timeout_seconds)
        application.state.object_store = MinioObjectStore(app_settings)
        application.state.transfer_semaphore = asyncio.Semaphore(app_settings.object_transfer_concurrency)
        application.state.upload_semaphore = asyncio.Semaphore(2)
        dispatcher = Dispatcher(app_settings, CeleryPublisher(application.state.celery_app))
        from app.modules.memory.jobs import MemoryDispatcher
        memory_dispatcher = (MemoryDispatcher(app_settings, CeleryPublisher(application.state.celery_app))
                             if app_settings.memory_enabled else None)
        stop = asyncio.Event()
        async def dispatch_loop():
            while not stop.is_set():
                try:
                    await asyncio.to_thread(dispatcher.tick)
                    if memory_dispatcher is not None:
                        await asyncio.to_thread(memory_dispatcher.tick)
                    if app_settings.attachment_enabled:
                        from app.modules.attachments.lifecycle import cleanup
                        await asyncio.to_thread(cleanup, dispatcher.engine, application.state.object_store)
                except Exception as error:
                    logging.getLogger(__name__).warning("Outbox tick failed error_type=%s", type(error).__name__)
                try:
                    await asyncio.wait_for(stop.wait(), app_settings.outbox_poll_seconds)
                except TimeoutError:
                    pass
        dispatch_task = asyncio.create_task(dispatch_loop()) if app_settings.outbox_dispatch_enabled else None
        qa = Executor(application.state.session_factory, app_settings)
        application.state.qa_executor = qa
        qa_task = asyncio.create_task(qa.loop()) if app_settings.qa_executor_enabled else None
        try:
            async with AsyncExitStack() as stack:
                if getattr(application.state, 'retrieval_mcp', None):
                    await stack.enter_async_context(application.state.retrieval_mcp.lifespan())
                yield
        finally:
            stop.set()
            qa.stop.set()
            if qa_task:
                await qa_task
            if dispatch_task:
                await dispatch_task
            dispatcher.close()
            if memory_dispatcher is not None:
                memory_dispatcher.close()
            application.state.object_store.close()
            await application.state.preview_runner.close()
            if journal_engine is not None:
                await journal_engine.dispose()
            await engine.dispose()

    application = FastAPI(
        title="Wenyuan Knowledge API",
        version="0.1.0",
        lifespan=lifespan,
        responses={
            404: {"model": ErrorResponse, "description": "资源不存在"},
            422: {"model": ErrorResponse, "description": "请求校验失败"},
            500: {"model": ErrorResponse, "description": "服务内部错误"},
        },
    )
    application.state.settings = app_settings
    application.state.celery_app = create_celery_app(app_settings)
    application.add_exception_handler(ApiError, handle_api_error)
    application.add_exception_handler(StarletteHTTPException, handle_http_error)
    application.add_exception_handler(RequestValidationError, handle_validation_error)
    application.add_exception_handler(Exception, handle_unexpected_error)
    application.include_router(api_router)
    if app_settings.wenyuan_mcp_enabled:
        from app.modules.retrieval_agent.mcp_server import RetrievalMcp
        endpoint = RetrievalMcp(application, app_settings)
        application.state.retrieval_mcp = endpoint
        application.mount('/', endpoint)
    application.add_middleware(UploadBodyLimit, max_bytes=app_settings.upload_max_batch_bytes + app_settings.upload_max_files * 65536 + 65536)

    application.middleware("http")(add_request_id)

    return application
