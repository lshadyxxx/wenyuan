"""Trace runs, run spans and usage (admins read all accounts; members only their own),
plus admin-only usage quota and alerts."""
from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.api.auth import require_admin, require_ready
from app.api.dependencies import get_session
from app.api.v1.telemetry.schemas import (AlertSummary, QuotaUpdate, QuotaView, RunStatus, TraceRunPage,
    TraceRunSpans, UsageAlerts, UsageSummary)
from app.modules.telemetry import quota, service

router = APIRouter(prefix='/api/v1/telemetry', tags=['telemetry'])


@router.get('/runs', response_model=TraceRunPage)
async def runs(date_from: date | None = Query(None, alias='from'), date_to: date | None = Query(None, alias='to'),
        account_id: UUID | None = None, status: RunStatus | None = None, missing_usage: bool | None = None,
        limit: int = Query(50, ge=1, le=100), cursor: str | None = Query(None, max_length=128),
        account=Depends(require_ready), db=Depends(get_session)):
    return await service.runs(db, account, date_from=date_from, date_to=date_to, account_id=account_id,
        status=status, missing_usage=missing_usage, limit=limit, cursor=cursor)


@router.get('/runs/{run_id}/spans', response_model=TraceRunSpans)
async def run_spans(run_id: UUID, account=Depends(require_ready), db=Depends(get_session)):
    return await service.run_spans(db, account, run_id)


@router.get('/usage', response_model=UsageSummary)
async def usage(value: date | None = Query(None, alias='date'), account=Depends(require_ready),
        db=Depends(get_session)):
    return await service.usage(db, account, value)


@router.get('/quota', response_model=QuotaView)
async def read_quota(account=Depends(require_admin), db=Depends(get_session)):
    return await quota.view(db)


@router.put('/quota', response_model=QuotaView)
async def update_quota(body: QuotaUpdate, account=Depends(require_admin), db=Depends(get_session)):
    result = await quota.save(db, account, body.model_dump())
    await db.commit()
    return result


@router.get('/alerts', response_model=UsageAlerts)
async def read_alerts(account=Depends(require_admin), db=Depends(get_session)):
    return await quota.alerts(db)


@router.get('/alerts/summary', response_model=AlertSummary)
async def alert_summary(account=Depends(require_admin), db=Depends(get_session)):
    return dict(unread=await quota.unread(db))


@router.post('/alerts/ack-all', response_model=UsageAlerts)
async def acknowledge_all(account=Depends(require_admin), db=Depends(get_session)):
    await quota.acknowledge(db, account)
    await db.commit()
    return await quota.alerts(db)


@router.post('/alerts/{alert_id}/ack', response_model=UsageAlerts)
async def acknowledge(alert_id: UUID, account=Depends(require_admin), db=Depends(get_session)):
    await quota.acknowledge(db, account, alert_id)
    await db.commit()
    return await quota.alerts(db)
