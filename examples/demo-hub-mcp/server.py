"""Synthetic read-only reorder data served through the MCP SDK."""
from datetime import date, datetime, timedelta, timezone
import hmac
import logging
import os
from pathlib import Path
import sqlite3
from typing import TypedDict

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

SHANGHAI_TIME = timezone(timedelta(hours=8))
BASE_DATE = (date.fromisoformat(os.environ['DEMO_HUB_BASE_DATE']) if os.environ.get('DEMO_HUB_BASE_DATE')
    else datetime.now(SHANGHAI_TIME).date())
DB = sqlite3.connect(':memory:', check_same_thread=False)
DB.row_factory = sqlite3.Row
DB.executescript(Path(__file__).with_name('seed.sql').read_text(encoding='utf-8'))
DB.execute('PRAGMA query_only=ON')
server = MCPServer('Wenyuan demonstration hub')
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
STATE_LABELS = ('待报价', '报价审核', '报价驳回', '翻单成功', '翻单失败', '物控审批', '核算驳回', '报价审核', '待终审')


class DemoPayload(TypedDict):
    records: list[dict]
    as_of: str
    truncated: bool
    data_label: str


def records(query, params):
    return [dict(row) for row in DB.execute(query, params).fetchall()]


def pack(rows, record_type, identity):
    return {
        'records': [{**row, 'record_type': record_type, 'record_id': str(row[identity])} for row in rows],
        'as_of': BASE_DATE.isoformat() + 'T00:00:00+08:00',
        'truncated': False,
        'data_label': 'demo',
    }


@server.tool(annotations=READ, structured_output=True, title='查询翻单', description='按翻单号、SKU 或型号模糊匹配演示翻单，最多返回 20 条。')
def pur_list_reorders(keyword: str, limit: int = 20) -> DemoPayload:
    pattern = '%' + keyword.replace('!', '!!').replace('%', '!%').replace('_', '!_') + '%'
    rows = records("SELECT * FROM reorders WHERE reorder_id LIKE ? ESCAPE '!' OR sku LIKE ? ESCAPE '!' "
        "OR marque LIKE ? ESCAPE '!' ORDER BY reorder_id LIMIT ?", (pattern, pattern, pattern, max(1, min(limit, 20))))
    for row in rows:
        row['state_label'] = STATE_LABELS[row['state']]
    return pack(rows, 'reorder', 'reorder_id')


@server.tool(annotations=READ, structured_output=True, title='查询库存周转', description='按 SKU 查询在库、在途、未交数量和近 7 天、近 30 天日均销量。')
def wms_get_stock_turnover(sku: str) -> DemoPayload:
    return pack(records('SELECT * FROM stock_turnover WHERE sku=?', (sku,)), 'stock_turnover', 'sku')


@server.tool(annotations=READ, structured_output=True, title='查询补货参数', description='按 SKU 查询下单时效、提货时效、安全天数和目标覆盖天数。')
def scm_get_replenish_params(sku: str) -> DemoPayload:
    return pack(records('SELECT * FROM replenish_params WHERE sku=?', (sku,)), 'replenish_params', 'sku')


@server.tool(annotations=READ, structured_output=True, title='查询工厂报价', description='按翻单号查询工厂采购单价、交期、起订量和箱规。')
def fac_get_quotes(reorder_id: str) -> DemoPayload:
    return pack(records('SELECT * FROM quotes WHERE reorder_id=?', (reorder_id,)), 'reorder_quote', 'reorder_id')


@server.tool(annotations=READ, structured_output=True, title='查询分平台核算', description='按翻单号查询各平台预估售价、包邮和自提毛利、售后占比与广告占比。')
def fin_get_reorder_accounting(reorder_id: str) -> DemoPayload:
    rows = records('SELECT * FROM accounting WHERE reorder_id=? ORDER BY platform', (reorder_id,))
    for row in rows:
        row['record_id'] = f"{row['reorder_id']}:{row['platform']}"
    return pack(rows, 'reorder_accounting', 'record_id')


@server.tool(annotations=READ, structured_output=True, title='查询换算汇率', description=(
    'from_currency 取 fin_get_reorder_accounting 返回的平台售价币种 currency；'
    'to_currency 取 fac_get_quotes 返回的工厂报价币种 currency。演示数据为 USD→CNY。'
    '该方向无记录时返回空，列为缺口，禁止自行取倒数。'))
def fin_get_fx_rate(from_currency: str, to_currency: str) -> DemoPayload:
    rows = records('SELECT * FROM fx WHERE from_currency=? AND to_currency=?', (from_currency, to_currency))
    return pack(rows, 'fx_rate', 'from_currency')


@server.tool(annotations=READ, structured_output=True, title='查询历史合同批次', description='按 SKU 查询历史批次号和合同数量，无历史合同时返回空批次数组。')
def pur_get_contract_batches(sku: str) -> DemoPayload:
    batches = [row['batch_no'] for row in records('SELECT batch_no FROM batches WHERE sku=? ORDER BY batch_no', (sku,))]
    return pack([dict(sku=sku, batch_numbers=batches, contract_count=len(batches))], 'contract_batches', 'sku')


class DemoAccess:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http':
            headers = dict(scope.get('headers', []))
            token = os.environ.get('DEMO_HUB_TOKEN', '')
            if token and not hmac.compare_digest(headers.get(b'authorization', b''), ('Bearer ' + token).encode()):
                await send({'type': 'http.response.start', 'status': 401, 'headers': []})
                await send({'type': 'http.response.body', 'body': b'Unauthorized'})
                return
            account = headers.get(b'x-wenyuan-account-id', b'').decode('ascii', errors='ignore')
            logging.getLogger('demo-hub').info('account_id=%s', account[:64])
        await self.app(scope, receive, send)


app = DemoAccess(server.streamable_http_app(streamable_http_path='/mcp', json_response=True, stateless_http=True, host='0.0.0.0'))

if __name__ == '__main__':
    import uvicorn

    uvicorn.run(app, host='0.0.0.0', port=int(os.environ.get('DEMO_HUB_PORT', '8766')))
