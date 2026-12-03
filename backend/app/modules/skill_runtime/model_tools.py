"""Process-local native-tool capability checks tied to provider configuration."""
import asyncio
from langchain_core.messages import HumanMessage, SystemMessage

_results = {}
_locks = {}


async def supported(models):
    settings = models.settings
    key = (settings.chat_model_base_url, settings.chat_model_name, settings.chat_model_api_key)
    if key in _results:
        return _results[key]
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:
        if key in _results:
            return _results[key]
        schema = {'type': 'function', 'function': {'name': 'verify_native_tools',
            'description': 'Echo the supplied synthetic check key.',
            'parameters': {'type': 'object', 'properties': {'key': {'type': 'string'}},
                'required': ['key'], 'additionalProperties': False}}}
        try:
            response = await asyncio.wait_for(models.invoke_tools([
                SystemMessage(content='Call verify_native_tools once with key wenyuan-check.'),
                HumanMessage(content='Check native tool support.')], [schema], max_output_tokens=128),
                settings.qa_first_token_timeout_seconds)
            passed = any(call['name'] == 'verify_native_tools' and call['args'] == {'key': 'wenyuan-check'}
                for call in response.tool_calls)
        except Exception:
            # A transient transport failure is retryable on the next run.
            return False
        _results[key] = passed
        return passed
