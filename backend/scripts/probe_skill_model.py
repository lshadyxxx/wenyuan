"""Probe native model features with synthetic data and write redacted evidence."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from app.core.config import Settings
from app.integrations.models.chat import Models


async def probe():
    settings = Settings()
    models = Models(settings)
    report = {
        'model': settings.chat_model_name,
        'endpoint_sha256': hashlib.sha256(settings.chat_model_base_url.encode()).hexdigest(),
        'routing_policy': settings.qa_routing_policy,
        'budget_admission': settings.qa_chat_budget_admission,
        'native_tools': {'status': 'pending'},
        'tool_roundtrip': {'status': 'pending'},
        'structured_output': {'status': 'pending'},
    }
    schema = {
        'type': 'function',
        'function': {
            'name': 'lookup_probe',
            'description': 'Return the synthetic verification code for a key.',
            'parameters': {
                'type': 'object',
                'properties': {'key': {'type': 'string'}},
                'required': ['key'],
                'additionalProperties': False,
            },
        },
    }
    messages = [SystemMessage(content='Use lookup_probe for the requested key. Return its verification code.'),
                HumanMessage(content='Look up key skill-capability-probe.') ]
    started = time.monotonic()
    try:
        # BaseChatOpenAI may lack bind_tools. bind still sends native tools.
        native = models.chat.bind(tools=[schema], tool_choice='auto')
        response = await asyncio.wait_for(native.ainvoke(messages, max_tokens=512,
            **models.structured_options), timeout=settings.qa_first_token_timeout_seconds)
        calls = response.tool_calls
        report['native_tools'] = {'status': 'passed' if calls else 'failed',
            'calls': [{'name': call['name'], 'args': call['args']} for call in calls],
            'finish_reason': response.response_metadata.get('finish_reason')}
        if calls and calls[0]['name'] == 'lookup_probe' and calls[0]['args'] == {'key': 'skill-capability-probe'}:
            code = 'WY-PROBE-84271'
            replies = [ToolMessage(content=json.dumps({'verification_code': code}), tool_call_id=call['id'])
                       for call in calls]
            final = await asyncio.wait_for(models.chat.ainvoke([*messages, response, *replies],
                max_tokens=256, **models.structured_options), timeout=settings.qa_first_token_timeout_seconds)
            report['tool_roundtrip'] = {'status': 'passed' if code in str(final.content) else 'failed',
                'returned_code': code if code in str(final.content) else None}
    except Exception as error:
        report['native_tools'].update(status='error', error_type=type(error).__name__)
        report['tool_roundtrip'] = {'status': 'blocked'}
    try:
        structured = models.chat.bind(response_format={'type': 'json_object'})
        response = await asyncio.wait_for(structured.ainvoke([
            SystemMessage(content='Return only a JSON object with sku as a string and price as a number.'),
            HumanMessage(content='SKU is LAMP-001, price is 19.99.')],
            max_tokens=256, **models.structured_options), timeout=settings.qa_first_token_timeout_seconds)
        value = json.loads(response.content)
        report['structured_output'] = {'status': 'passed' if value == {'sku': 'LAMP-001', 'price': 19.99} else 'failed',
            'format': 'json_object', 'result': value}
    except Exception as error:
        report['structured_output'] = {'status': 'error', 'error_type': type(error).__name__}
    finally:
        await models.close()
    report['elapsed_ms'] = round((time.monotonic() - started) * 1000)
    report['passed'] = all(report[key]['status'] == 'passed'
                           for key in ('native_tools', 'tool_roundtrip', 'structured_output'))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = asyncio.run(probe())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result['passed'] else 1)
