"""Synthetic read-only ERP data served through the official MCP SDK."""
from datetime import datetime, date, timedelta
import hmac
import logging
import os
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

BASE_DATE = date.fromisoformat(os.environ['DEMO_ERP_BASE_DATE']) if os.environ.get('DEMO_ERP_BASE_DATE') else datetime.now(ZoneInfo('Asia/Shanghai')).date()
DB = sqlite3.connect(':memory:', check_same_thread=False)
DB.row_factory = sqlite3.Row
DB.executescript(Path(__file__).with_name('seed.sql').read_text(encoding='utf-8'))
DB.execute('PRAGMA query_only=ON')
server = MCPServer('Wenyuan demonstration ERP')
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def records(query, params=()):
    return [dict(row) for row in DB.execute(query, params).fetchall()]


def pack(rows, record_type, identity):
    return {'records': [{'record_type': record_type, 'record_id': str(row[identity]), **row} for row in rows],
        'as_of': BASE_DATE.isoformat() + 'T00:00:00+08:00', 'truncated': False, 'data_label': 'demo'}


@server.tool(annotations=READ, title='查询商品资料', description='按 SKU 查询演示商品的名称、重量和包装尺寸。')
def get_product(sku: str) -> dict:
    return pack(records('SELECT * FROM products WHERE sku=?', (sku,)), 'product', 'sku')


@server.tool(annotations=READ, title='搜索商品', description='按商品名称关键词搜索演示商品，最多返回 20 条。')
def search_products(keyword: str, limit: int = 20) -> dict:
    return pack(records('SELECT * FROM products WHERE name LIKE ? LIMIT ?', ('%' + keyword + '%', max(1, min(limit, 20)))), 'product', 'sku')


@server.tool(annotations=READ, title='查询采购成本', description='按 SKU 查询演示商品的单位采购成本及币种。')
def get_purchase_cost(sku: str) -> dict:
    return pack(records('SELECT * FROM costs WHERE sku=?', (sku,)), 'purchase_cost', 'sku')


@server.tool(annotations=READ, title='查询头程运费', description='按物流渠道和目的地查询演示头程运费及其计费规则。')
def get_freight_rate(channel: str, destination: str) -> dict:
    return pack(records('SELECT *,channel AS record_key FROM freight WHERE channel=? AND destination=?', (channel, destination)), 'freight_rate', 'record_key')


@server.tool(annotations=READ, title='查询汇率', description='按源币种和目标币种查询演示换算汇率。')
def get_fx_rate(from_currency: str, to_currency: str) -> dict:
    return pack(records('SELECT *,from_currency AS record_key FROM fx WHERE from_currency=? AND to_currency=?', (from_currency, to_currency)), 'fx_rate', 'record_key')


@server.tool(annotations=READ, title='查询供应商', description='按品项关键词查找演示供应商，返回供应商评级及是否首次合作。')
def list_suppliers(item_keyword: str) -> dict:
    rows = records('SELECT * FROM suppliers WHERE item_keyword LIKE ?', ('%' + item_keyword + '%',))
    for row in rows:
        row['first_cooperation'] = bool(row['first_cooperation'])
    return pack(rows, 'supplier', 'supplier_id')


@server.tool(annotations=READ, title='查询供应商报价', description='按品项关键词查询演示报价，包括起订量、交期、阶梯单价和有效期。')
def get_supplier_quotes(item_keyword: str) -> dict:
    rows = records('SELECT q.* FROM quotes q JOIN suppliers s USING(supplier_id) WHERE s.item_keyword LIKE ?', ('%' + item_keyword + '%',))
    for row in rows:
        row['valid_until'] = (BASE_DATE + timedelta(days=row.pop('valid_offset'))).isoformat()
        row['tiers'] = records('SELECT min_qty,unit_price FROM tiers WHERE supplier_id=? ORDER BY min_qty', (row['supplier_id'],))
    return pack(rows, 'supplier_quote', 'supplier_id')


@server.tool(annotations=READ, title='查询框架合同', description='按供应商编号查询演示框架合同，返回合同状态、付款与验收条款及到期日。')
def get_purchase_contract(supplier_id: str) -> dict:
    rows = records('SELECT * FROM contracts WHERE supplier_id=?', (supplier_id,))
    for row in rows:
        row['expires_on'] = (BASE_DATE + timedelta(days=row.pop('expiry_offset'))).isoformat()
    return pack(rows, 'purchase_contract', 'supplier_id')


class DemoAccess:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http':
            headers = dict(scope.get('headers', []))
            token = os.environ.get('DEMO_ERP_TOKEN', '')
            if token and not hmac.compare_digest(headers.get(b'authorization', b''), ('Bearer ' + token).encode()):
                await send({'type': 'http.response.start', 'status': 401, 'headers': []})
                await send({'type': 'http.response.body', 'body': b'Unauthorized'})
                return
            account = headers.get(b'x-wenyuan-account-id', b'').decode('ascii', errors='ignore')
            logging.getLogger('demo-erp').info('account_id=%s', account[:64])
        await self.app(scope, receive, send)


app = DemoAccess(server.streamable_http_app(json_response=True, stateless_http=True, host='0.0.0.0'))

if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='0.0.0.0', port=int(os.environ.get('DEMO_ERP_PORT', '8765')))
