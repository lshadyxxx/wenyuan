"""App-owned tool output limits and secret redaction."""
import json
import os
import re
from dotenv import dotenv_values
from app.core.config import PROJECT_ENV_FILE


class ToolPayloads:
    def __init__(self, settings):
        configured = dotenv_values(PROJECT_ENV_FILE)
        values = [value for key, value in settings.model_dump().items()
            if any(word in key for word in ('token', 'api_key', 'password', 'secret'))
            and isinstance(value, str) and value]
        values.extend(os.environ.get(server['auth_env']) or configured.get(server['auth_env'])
            for server in settings.mcp_servers if server.get('auth_env'))
        self.secrets = sorted({value for value in values if value}, key=len, reverse=True)
        self.limit = settings.skill_tool_result_max_bytes

    def clean(self, value):
        if isinstance(value, dict):
            return {key: '[REDACTED]' if re.search(r'(?i)token|password|secret|api.?key|authorization', key)
                else self.clean(child) for key, child in value.items()}
        if isinstance(value, list):
            return [self.clean(child) for child in value]
        if isinstance(value, str):
            for secret in self.secrets:
                value = value.replace(secret, '[REDACTED]')
        return value

    def bounded(self, value):
        value = self.clean(value)
        encoded = json.dumps(value, ensure_ascii=False, default=str).encode()
        if len(encoded) <= self.limit:
            return value, False
        return {'truncated': True, 'preview': encoded[:self.limit].decode('utf-8', errors='ignore')}, True
