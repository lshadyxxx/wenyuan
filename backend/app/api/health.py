import asyncio
from typing import Literal

from fastapi import APIRouter, Request, Depends
from app.api.auth import require_admin
from pydantic import BaseModel
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import inspect, text

from app.processing.formats import engine_capabilities

router = APIRouter(prefix="/api/v1/health", tags=["health"])


class ServiceComponent(BaseModel):
    status: Literal["ready", "unavailable", "not_configured", "not_implemented"]
    message: str


class ParsingReadiness(ServiceComponent):
    engines: dict[str, ServiceComponent]


class ServiceComponents(BaseModel):
    database: ServiceComponent
    broker: ServiceComponent
    worker: ServiceComponent
    storage: ServiceComponent
    parsing: ParsingReadiness
    indexing: ServiceComponent
    qa: ServiceComponent


class ServiceReadiness(BaseModel):
    status: Literal["ready", "degraded"]
    components: ServiceComponents


class ServiceLiveness(BaseModel):
    status: Literal["alive"]


@router.get("/live", response_model=ServiceLiveness)
async def live() -> dict[str, str]:
    return {"status": "alive"}


def _parsing_status(settings):
    engines = {}
    for engine, state in engine_capabilities(settings).items():
        status = "ready" if state["available"] else ("not_configured" if state["verified"] else "not_implemented")
        engines[engine] = {"status": status, "message": state["reason"] or "已验证组合的依赖与配置齐全；实际可用性以解析任务为准"}
    status = "ready" if any(value["status"] == "ready" for value in engines.values()) else "not_configured"
    return {"status": status, "message": "按引擎汇总已验证格式的配置就绪状态", "engines": engines}


async def _indexing_status(settings):
    from app.modules.indexing.policy import input_tokens, IndexFailure, ERRORS
    if not settings.indexing_enabled:return {'status':'not_configured','message':'索引尚未启用'}
    try:
        input_tokens('索引就绪检查',settings)
        def probe():
            from app.integrations.milvus import VectorStore
            client=VectorStore(settings.model_copy(update={'index_request_timeout_seconds':2}))
            try:
                if not client.ensure(read_only=True):
                    return {'status':'ready','message':'索引配置与 Milvus 连接可用；首个索引任务将建立并核验集合，未调用付费模型'}
                return {'status':'ready','message':'分词器与 Milvus 集合核验通过；供应商实际可用性以索引任务为准'}
            finally:client.close()
        return await asyncio.wait_for(asyncio.to_thread(probe),5)
    except IndexFailure as error:return {'status':'unavailable','message':ERRORS[error.code]}
    except Exception:return {'status':'unavailable','message':'索引分词器或 Milvus 连接暂不可用'}


async def _worker_status(request: Request) -> dict[str, str]:
    try:
        replies = await asyncio.wait_for(
            asyncio.to_thread(
                request.app.state.celery_app.control.ping,
                timeout=0.5,
                limit=1,
            ),
            timeout=1.5,
        )
    except Exception:
        replies = []
    if replies:
        return {"status": "ready", "message": "Celery Worker 已响应"}
    return {"status": "unavailable", "message": "未收到 Celery Worker 响应"}


@router.get("/ready", response_model=ServiceReadiness, dependencies=[Depends(require_admin)])
async def ready(request: Request):
    settings = request.app.state.settings
    try:
        async with request.app.state.session_factory() as session:
            await session.execute(text("SELECT 1"))
            migrated = await session.run_sync(
                lambda sync_session: inspect(sync_session.connection()).has_table(
                    "knowledge_bases"
                )
            )
        if not migrated:
            raise RuntimeError("Database schema is not migrated")
        database = {"status": "ready", "message": "PostgreSQL 可用"}
    except Exception:
        database = {"status": "unavailable", "message": "业务数据库不可用"}

    redis = Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=0.5,
        socket_timeout=0.5,
    )
    try:
        await redis.ping()
        broker = {"status": "ready", "message": "Redis Broker 可用"}
    except (RedisError, OSError):
        broker = {"status": "unavailable", "message": "Redis Broker 不可用"}
    finally:
        await redis.aclose()

    worker = (
        await _worker_status(request)
        if broker["status"] == "ready"
        else {"status": "unavailable", "message": "Redis Broker 不可用"}
    )
    try:
        async with request.app.state.transfer_semaphore:
            private = await asyncio.to_thread(request.app.state.object_store.ready)
        storage = {"status": "ready" if private else "unavailable", "message": "私有 MinIO Bucket 可用" if private else "业务 Bucket 存在公开策略，请先移除"}
    except Exception:
        storage = {"status": "unavailable", "message": "MinIO 原文存储不可用"}
    components = {
        "database": database,
        "storage": storage,
        "broker": broker,
        "worker": worker,
        "parsing": _parsing_status(settings),
        "indexing": await _indexing_status(settings),
        "qa": await _qa_status(request),
    }
    blocking = {"database", "broker", "worker"}
    overall = (
        "ready"
        if all(components[name]["status"] == "ready" for name in blocking)
        else "degraded"
    )
    return {"status": overall, "components": components}


async def _qa_status(request):
    from app.modules.qa.service import check_configuration
    try:
        check_configuration(request.app.state.settings)
    except Exception:
        return {'status': 'not_configured', 'message': '问答模型、检索或执行器配置未就绪，请检查根目录 .env'}
    try:
        async with request.app.state.session_factory() as db:
            migrated = await db.run_sync(lambda session: all(inspect(session.connection()).has_table(name)
                for name in ('sessions', 'messages', 'qa_requests', 'run_events')))
        if not migrated:
            raise RuntimeError()
    except Exception:
        return {'status': 'unavailable', 'message': '问答数据库尚未迁移或暂不可用'}
    message = '单库问答接口与执行器已接入，配置齐全；实际模型可用性以回答结果为准，检查未调用付费模型'
    if request.app.state.settings.qa_chat_budget_admission == 'tokenizer':
        import json
        from app.integrations.models.chat_budget import tokenizer_drift
        message += '。当前 API 进程 tokenizer 漂移闸门 ' + json.dumps(tokenizer_drift.status(), separators=(',', ':'))
    return {'status': 'ready', 'message': message}
