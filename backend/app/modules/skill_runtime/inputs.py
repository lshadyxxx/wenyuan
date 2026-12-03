"""Keep model-proposed changes grounded in the current user message."""
import re
from decimal import Decimal


def grounded_patch(patch, question, schema):
    text = question.casefold()
    numeric_text = re.sub(r'[a-z]+[-_][a-z0-9_-]+', '', text)
    numbers = {Decimal(value) for value in re.findall(r'(?<![0-9a-z_.])-?\d+(?:\.\d+)?', numeric_text)}
    percentages = {Decimal(value) / 100 for value in re.findall(r'(\d+(?:\.\d+)?)\s*[%％]', text)}
    aliases = {'demomart-us': ('美国', '美国站', 'demomart-us'),
               'demomart-jp': ('日本', '日本站', 'demomart-jp')}
    accepted = {}
    for key, value in patch.items():
        field = schema['properties'][key]
        if value is None:
            label = field.get('description', key)
            if re.search(r'清空|删除|取消|去掉|不设|移除', text) and (key in text or label in text):
                accepted[key] = None
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            candidates = numbers | percentages
            if key == 'target_margin':
                candidates = percentages
            if Decimal(str(value)) in candidates:
                accepted[key] = value
        elif isinstance(value, str) and value.strip():
            terms = aliases.get(value.casefold(), (value.casefold(),))
            if any(term in text for term in terms):
                accepted[key] = value
    return accepted
