"""Official MCP streamable HTTP sessions scoped to one account and run."""
import asyncio
from contextlib import AsyncExitStack
import json
import os

from dotenv import dotenv_values
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import PaginatedRequestParams

from app.core.config import PROJECT_ENV_FILE


class McpConnections:
    def __init__(self, settings, account_id=None, run_id=None):
        self.settings = settings
        self.account_id, self.run_id = account_id, run_id
        self.stack = AsyncExitStack()
        self.sessions = {}

    async def __aenter__(self):
        await self.stack.__aenter__()
        return self

    async def __aexit__(self, *args):
        return await self.stack.__aexit__(*args)

    async def session(self, server_id):
        if server_id in self.sessions:
            return self.sessions[server_id]
        config = next((item for item in self.settings.mcp_servers if item['id'] == server_id), None)
        if config is None:
            raise ValueError('connector_not_configured')
        headers = {}
        auth_env = config.get('auth_env')
        if auth_env:
            token = os.environ.get(auth_env) or dotenv_values(PROJECT_ENV_FILE).get(auth_env)
            if token:
                headers['Authorization'] = 'Bearer ' + token
        if self.account_id is not None:
            headers['X-Wenyuan-Account-Id'] = str(self.account_id)
        if self.run_id is not None:
            headers['X-Wenyuan-Run-Id'] = str(self.run_id)
        timeout = float(config.get('timeout_seconds', 15))
        client = await self.stack.enter_async_context(httpx2.AsyncClient(headers=headers, timeout=timeout, trust_env=False))
        streams = await self.stack.enter_async_context(streamable_http_client(config['url'], http_client=client))
        session = await self.stack.enter_async_context(ClientSession(streams[0], streams[1], read_timeout_seconds=timeout))
        await session.initialize()
        self.sessions[server_id] = session
        return session

    async def discover(self, server_id):
        session = await self.session(server_id)
        tools, cursor, seen = [], None, set()
        while True:
            page = await session.list_tools(params=PaginatedRequestParams(cursor=cursor) if cursor else None)
            tools.extend(tool.model_dump(mode='json', by_alias=True, exclude_none=True) for tool in page.tools)
            cursor = page.next_cursor
            if not cursor:
                return tools
            if cursor in seen or len(tools) > 4096:
                raise ValueError('invalid_tools_pagination')
            seen.add(cursor)

    async def call(self, server_id, name, args, *, before_dispatch=None):
        async def request():
            # SDK task groups and their cancellation scopes belong to this
            # attempt's task. Close them before returning a result or error.
            async with McpConnections(self.settings, self.account_id, self.run_id) as connection:
                session = await connection.session(server_id)
                config = next(item for item in self.settings.mcp_servers if item['id'] == server_id)
                if before_dispatch is not None:
                    await before_dispatch()
                response = await asyncio.wait_for(session.call_tool(name, args), float(config.get('timeout_seconds', 15)))
                content = response.structured_content
                if content is None:
                    content = chr(10).join(item.text for item in response.content if getattr(item, 'type', None) == 'text')
                    try:
                        content = json.loads(content)
                    except (ValueError, TypeError):
                        pass
                return content, bool(response.is_error)

        return await asyncio.create_task(request())
