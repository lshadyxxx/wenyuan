"""Pure policy: scope, sensitive screening, identity and time parsing.

This module has no database dependency so it can be exercised without a
PostgreSQL fixture.  Database-backed eligibility checks live in repository.py.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import UTC, date, datetime, time, timedelta

# Standard attributes are deliberately small.  New attributes may be created
# through controlled extension, but they start append-only until their update
# semantics are explicitly understood.
STANDARD_ATTRIBUTES: dict[str, dict] = {
    'profile.name': dict(display='姓名', value_type='text', cardinality='single', scope_kind='global', update_policy='correct', aliases=('姓名', '名字', '本名', '真实姓名', '我叫', 'name')),
    'profile.preferred_name': dict(display='称呼偏好', value_type='text', cardinality='single', scope_kind='global', update_policy='correct', aliases=('称呼', '叫我', '昵称偏好', 'preferred name')),
    'preference.response_style': dict(display='回答偏好', value_type='text', cardinality='multi', scope_kind='global', update_policy='add_remove', aliases=('回答风格', '回答偏好', '表达偏好', '回复风格')),
    'profile.skill': dict(display='技能', value_type='set', cardinality='multi', scope_kind='global', update_policy='add_remove', aliases=('技能', '擅长', '会做', 'skill')),
    'profile.location': dict(display='常驻地', value_type='text', cardinality='single', scope_kind='global', update_policy='correct', aliases=('常驻', '所在城市', '住在', 'location')),
    'project.goal': dict(display='项目目标', value_type='text', cardinality='single', scope_kind='topic', update_policy='correct', aliases=('项目目标', '目标', 'goal')),
    'project.status': dict(display='项目状态', value_type='text', cardinality='single', scope_kind='topic', update_policy='correct', aliases=('项目状态', '进度', '状态', 'status')),
    'project.decision': dict(display='项目决定', value_type='text', cardinality='single', scope_kind='topic', update_policy='correct', aliases=('项目决定', '决定', '确定用', 'decision')),
    'project.constraint': dict(display='项目约束', value_type='text', cardinality='single', scope_kind='topic', update_policy='correct', aliases=('项目约束', '限制', '约束', 'constraint')),
    'project.blocker': dict(display='项目阻塞', value_type='text', cardinality='single', scope_kind='topic', update_policy='correct', aliases=('阻塞', '卡点', '待解决', 'blocker')),
    'project.fact': dict(display='项目事实', value_type='text', cardinality='single', scope_kind='topic', update_policy='correct', aliases=('项目事实', '项目信息', 'fact')),
    'experience.method': dict(display='个人经验', value_type='experience', cardinality='single', scope_kind='any', update_policy='append', aliases=('经验', '方法', '做法', '经验卡', 'method')),
    'event.occurred': dict(display='事件', value_type='event', cardinality='event', scope_kind='any', update_policy='append', aliases=('事件', '发生', '当时', 'event')),
    'general.fact': dict(display='个人事实', value_type='text', cardinality='single', scope_kind='global', update_policy='correct', aliases=('个人事实', '一般事实', 'general fact')),
}

ALIASES: dict[str, str] = {}
for _key, _definition in STANDARD_ATTRIBUTES.items():
    ALIASES[_key.lower()] = _key
    ALIASES[_definition['display'].lower()] = _key
    for _alias in _definition['aliases']:
        ALIASES[_alias.lower()] = _key


def normalize_name(value: str, limit: int = 80) -> str:
    text = unicodedata.normalize('NFKC', value or '')
    text = re.sub(r'\s+', ' ', text).strip()
    return text[:limit]


def normalize_attribute(raw: str | None) -> tuple[str, dict, bool]:
    """Return (canonical_key, definition, created_extension).

    Unknown attributes become ``custom.<slug>`` definitions with append-only
    semantics: an unclear update must not silently overwrite a prior value.
    Privilege-looking names cannot create authorization-like fields.

    Server-owned synonym normalization: a standard concept contained in a
    longer model phrase (for example ``用户常驻城市``) still maps to the same
    canonical attribute, so a model cannot evade a deletion barrier merely by
    inventing a longer attribute name.  Only CJK aliases are matched by
    containment; short English tokens would produce accidental matches.
    """
    text = normalize_name(raw or '', 120).lower()
    if not text:
        text = 'general.fact'
    if text in ALIASES:
        key = ALIASES[text]
        return key, STANDARD_ATTRIBUTES[key], False
    for alias, key in sorted(ALIASES.items(), key=lambda item: len(item[0]), reverse=True):
        if len(alias) >= 2 and re.search(r'[一-鿿]', alias) and alias in text:
            return key, STANDARD_ATTRIBUTES[key], False
    if text.startswith('custom.'):
        text = text[7:]
    slug = re.sub(r'[^0-9a-z一-鿿._-]+', '-', text).strip('-._') or 'fact'
    if any(bad in slug for bad in ('owner', 'permission', 'role', 'auth', 'system', 'token', 'password', 'api_key')):
        slug = 'fact-' + hashlib.sha256(slug.encode()).hexdigest()[:8]
    key = 'custom.' + slug[:80]
    definition = dict(display=normalize_name(raw or '自定义属性', 80), value_type='text',
        cardinality='single', scope_kind='any', update_policy='append', extension=True)
    return key, definition, True


def title_for_attribute(key: str) -> str:
    if key in STANDARD_ATTRIBUTES:
        return STANDARD_ATTRIBUTES[key]['display']
    return key


def is_project_attribute(key: str) -> bool:
    return key.startswith('project.')


def attribute_allows_global(key: str) -> bool:
    definition = STANDARD_ATTRIBUTES.get(key)
    if definition is None:
        return True
    return definition['scope_kind'] in ('global', 'any')


SENSITIVE_RULES = (
    ('id_card', re.compile(r'(?<!\d)\d{17}[\dXx](?!\d)')),
    ('bank_card', re.compile(r'(?<!\d)(?:\d[ -]?){15,18}\d(?!\d)')),
    ('password', re.compile(r'(?:密码|口令|password|passwd)\s*(?:是|为|:|：)?\s*[^\s，。；;]{3,64}', re.IGNORECASE)),
    ('verification_code', re.compile(r'(?:验证码|动态码|verification code|otp)\s*(?:是|为|:|：)?\s*\d{4,8}', re.IGNORECASE)),
    ('api_key', re.compile(r'(?:api[_ -]?key|secret[_ -]?key|access[_ -]?token|bearer)\s*(?:是|为|:|：)?\s*[A-Za-z0-9_./+\-=]{8,}', re.IGNORECASE)),
    ('health', re.compile(r'(?:健康诊断|诊断结果|病历|确诊|患病|用药|手术|抑郁症|癌症|糖尿病|怀孕|HIV|艾滋病)', re.IGNORECASE)),
)


def screen_sensitive(text: str) -> list[dict]:
    findings: list[dict] = []
    for kind, pattern in SENSITIVE_RULES:
        for match in pattern.finditer(text or ''):
            findings.append(dict(kind=kind, start=match.start(), end=match.end(), text=match.group(0)))
    findings.sort(key=lambda row: (row['start'], row['end']))
    # Do not report overlapping fragments twice.
    unique: list[dict] = []
    for row in findings:
        if unique and row['start'] < unique[-1]['end']:
            if row['kind'] != unique[-1]['kind']:
                unique[-1]['kind'] = 'sensitive'
            unique[-1]['end'] = max(unique[-1]['end'], row['end'])
            unique[-1]['text'] = text[unique[-1]['start']:unique[-1]['end']]
            continue
        unique.append(dict(row))
    return unique


def redact_sensitive(text: str) -> tuple[str, list[dict]]:
    findings = screen_sensitive(text)
    if not findings:
        return text, []
    parts, cursor = [], 0
    for row in findings:
        parts.append(text[cursor:row['start']])
        parts.append('【已屏蔽敏感内容】')
        cursor = row['end']
    parts.append(text[cursor:])
    return ''.join(parts), findings


EXPLICIT_REMEMBER = re.compile(
    r'(?:请|帮我|帮忙|麻烦)?\s*(?:记住(?!了)|记一下|记下|记牢|remember)', re.IGNORECASE)
HISTORY_INTENT = re.compile(r'(?:之前|以前|当时|上次|历史上|原来|原话|当时是|为什么|原因|怎么决定|怎么定|决定了什么)')
CROSS_TOPIC_INTENT = re.compile(r'(?:其他项目|另一个项目|别的项目|所有项目|跨项目|全部主题|所有主题|别的主题|其他主题)')
AMBIGUOUS_TOPIC = re.compile(r'(?:上次那个|之前那个|那个项目|那个事|继续上次|接着上次|上次说的)')


def explicit_remember(text: str) -> bool:
    return bool(EXPLICIT_REMEMBER.search(text or ''))


def history_intent(text: str) -> bool:
    return bool(HISTORY_INTENT.search(text or ''))


def cross_topic_intent(text: str) -> bool:
    return bool(CROSS_TOPIC_INTENT.search(text or ''))


def ambiguous_topic_reference(text: str) -> bool:
    return bool(AMBIGUOUS_TOPIC.search(text or ''))


PERSONAL_REFERENCE = re.compile(
    r'(?:我|本人|自己|姓名|名字|称呼|昵称|住在|所在城市|常驻|技能|擅长|偏好|风格|习惯|记住)')


def personal_reference(text: str) -> bool:
    """A cheap guard before recall of global personal facts.

    Project facts still require an explicit topic; this only prevents dumping
    unrelated global facts into ordinary questions that never refer to the user.
    """
    return bool(PERSONAL_REFERENCE.search(text or ''))


QUESTION_ASSERTION = re.compile(
    r'(?:是什么|是多少|为什么|怎么办|如何|是否|有没有|能不能|可不可以|吗)\s*[？?]?\s*$')
HYPOTHETICAL = re.compile(r'(?:如果|假如|假设|要是)')
THIRD_PARTY = re.compile(
    r'(?:^|[，。；;！!、\s])(?:他|她|他们|她们|别人|有人|朋友|同事|领导|家人|老板|老师|客户|'
    r'助手|机器人|我(?:的)?(?:朋友|同事|领导|家人|老板|妈妈|爸爸|父亲|母亲|妻子|丈夫|儿子|女儿|'
    r'哥哥|姐姐|弟弟|妹妹))')
REPORTED_SPEECH = re.compile(
    r'(?:助手|模型|AI|人工智能|系统|机器人|客服|对方|他|她)[^。；;！!]{0,12}'
    r'(?:说|表示|认为|提到|声称|告诉|建议)')
NEGATION = re.compile(r'(?:不|没|没有|并非|不是|从未|从不|不再|别|勿)')
NEGATED_PREDICATE = re.compile(r'^\s*(?:我)?(?:不|没|没有|并非|不是|从未|从不)')


def _condition_text(condition) -> str:
    if isinstance(condition, dict):
        return ' '.join(str(value) for _, value in sorted(condition.items()))
    return str(condition or '')


def _normalized_text(text: str) -> str:
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', text or '')).strip().lower()


def _units(text: str) -> list[str]:
    """Ordered informative units: Latin/number runs and single CJK characters."""
    return re.findall(r'[a-z0-9]+|[一-鿿]', _normalized_text(text))


# A rewrite may add only neutral connectives; any other unmatched unit means
# the value says something the source does not.  Negation tokens are never
# neutral.
_REWRITE_CONNECTIVES = set('的了着过地得呢吧啊呀哦嘛就也还和与及并而或')
# Scope framing is normal in a condition ("仅针对…的特殊合同" for "在…的
# 特殊合同里").  These function words carry no condition content; all content
# units must still appear in order.
_CONDITION_CONNECTIVES = set('仅只针对限于在里中的了着过地得和与及并而或就也还为此该本个条')
# A request/preference can be restated positively without adding a new fact
# ("请用简洁的方式回答我" -> "喜欢简洁回答").  Only this small positive
# framing vocabulary may be added, and only to preference attributes; a
# negative or other added predicate is still rejected.
_PREFERENCE_FRAMING = ('喜欢', '偏好', '倾向', '希望', '习惯', '想要', '爱')
_STRUCT_LABEL = re.compile(r'(?:任务|方法|前提|例外|规则)\s*[：:]')
_SEGMENT_SPLIT = re.compile(r'[、；;。！？!?\n（）()：:，,]+')


def _segments(text: str) -> list[str]:
    """Split a rendered value into independently verifiable assertions."""
    cleaned = _STRUCT_LABEL.sub('', text or '')
    parts = [part.strip() for part in _SEGMENT_SPLIT.split(cleaned)]
    parts = [part for part in parts if _units(part)]
    return parts or ([cleaned.strip()] if _units(cleaned) else [])


def _ordered_supported(value: str, span: str) -> bool:
    """Every informative unit of ``value`` appears in ``span`` in order.

    This is deliberately order-sensitive: character/token sets cannot tell
    "先测试后上线" from "先上线后测试", nor "A 负责发布" from "B 负责发布".
    """
    units = _units(value)
    haystack = _units(span)
    if not units:
        return True
    if not haystack:
        return False
    cursor = 0
    for unit in units:
        found = -1
        for index in range(cursor, len(haystack)):
            if haystack[index] == unit:
                found = index
                break
        if found < 0:
            # An added neutral connective is tolerable; a content unit is not.
            if unit in _REWRITE_CONNECTIVES:
                continue
            return False
        cursor = found + 1
    return True


def _sentence_parts(text: str) -> list[str]:
    parts = [match.group(0).strip() for match in re.finditer(
        r'[^。！？!?\n]+[。！？!?]?', text or '')]
    return [part for part in parts if part]


def _supporting_sentences(segment: str, quote: str, context: str) -> list[str]:
    """Sentences that can support one value segment on their own.

    A quote may span several sentences, but a value assembled from pieces of
    different sentences (for example the subject of one project and the
    decision of another) is not source-supported.
    """
    position = context.find(quote) if quote else -1
    if position < 0:
        candidates = _sentence_parts(quote or context)
    else:
        left, right = _sentence_bounds(context, position, position + len(quote))
        candidates = _sentence_parts(context[left:right])
    supported = []
    literal = _normalized_text(segment)
    for sentence in candidates:
        normalized = _normalized_text(sentence)
        if literal and literal in normalized:
            supported.append(sentence)
        elif _ordered_supported(segment, sentence):
            supported.append(sentence)
    return supported


def _condition_supported(text: str, context: str) -> list[str]:
    """Sentences that support a condition, allowing scope framing words."""
    content_units = [unit for unit in _units(text) if unit not in _CONDITION_CONNECTIVES]
    if not content_units:
        return []
    literal = _normalized_text(text)
    supported = []
    for sentence in _sentence_parts(context):
        normalized = _normalized_text(sentence)
        if literal and literal in normalized:
            supported.append(sentence)
            continue
        haystack = _units(sentence)
        cursor = 0
        matched = True
        for unit in content_units:
            found = -1
            for index in range(cursor, len(haystack)):
                if haystack[index] == unit:
                    found = index
                    break
            if found < 0:
                matched = False
                break
            cursor = found + 1
        if matched:
            supported.append(sentence)
    return supported


# A necessary condition changes the truth value of the claim.  A value that
# drops it is not an equivalent restatement, even when its units are a
# subsequence of the source.  The pattern is a general condition gate, not a
# sentence fixture: it requires an explicit condition marker and a consequent
# marker.
_NECESSARY_CONDITION = re.compile(
    r'(?:只有|唯有|除非|必须|需要)\s*([^。；;！!？?\n]{1,60}?)\s*[，,]?\s*'
    r'(?:才|方可|才能|始可)')
_QUALIFIER_HEAD = re.compile(r'^(?:当|若|如果|在)\s*')
_QUALIFIER_TAIL = re.compile(r'\s*(?:的时候|情况下|前提下|时|的话)$')
# Wishes, plans and uncertainty do not establish a current fact.  Preference
# attributes are exempt: a preference is itself an expression of what the owner
# wants, and ``profile.preferred_name`` / ``project.goal`` are preference-like.
_ASPIRATION = re.compile(
    r'(?:希望|渴望|想要|打算|'
    r'计划(?:要|将|会|去|做|搬|换|住|在|于|是|明年|下个月|未来|以后)'
    r'|(?:我|我们|本人)的?计划'
    r'|准备(?:要|去|做|搬|换|住|在|买|学|用|发布|上线|开始|于|到)'
    r'|梦想|考虑(?:要|去|换|搬|住|在|用|是否|一下)|'
    r'未来|将来|以后|总有一天)')
_UNCERTAINTY = re.compile(
    r'(?:可能|也许|或许|大概|说不定|似乎|好像|估计|应该是)')
_PREFERENCE_LIKE = ('profile.preferred_name', 'project.goal')


def _preference_like(attribute_key: str | None) -> bool:
    return bool(attribute_key) and (
        attribute_key.startswith('preference.') or attribute_key in _PREFERENCE_LIKE)


def _qualifier(text: str) -> str:
    return _QUALIFIER_TAIL.sub('', _QUALIFIER_HEAD.sub('', (text or '').strip(' ，,')))


def _required_condition_reason(value: str, conditions: list | None, sentence: str) -> str | None:
    """Reject a value that drops a necessary condition stated by its source.

    The condition may be preserved by the value itself (the full qualified
    sentence) or by a server-verified condition supplied with the candidate.
    Merely saying the consequent is not enough.
    """
    for match in _NECESSARY_CONDITION.finditer(sentence or ''):
        qualifier = _qualifier(match.group(1))
        if not qualifier:
            continue
        if _ordered_supported(qualifier, value):
            continue
        preserved = False
        for condition in conditions or []:
            text = _condition_text(condition)
            if _ordered_supported(qualifier, text):
                preserved = True
                break
        if not preserved:
            return 'required_condition_dropped'
    return None


def _value_clause(sentence: str, candidate: str) -> str:
    """Return the clause that carries the candidate inside its sentence."""
    position = (sentence or '').find((candidate or '').strip())
    if position < 0:
        return sentence or ''
    left, right = clause_bounds(sentence, position, position + len(candidate.strip()))
    return sentence[left:right]


def _modality_reason(value: str, sentence: str, attribute_key: str | None,
                     topic_names: list[str] | None = None) -> str | None:
    """Reject wishes/plans/uncertainty stored as a current fact.

    Only the clause carrying the value is inspected, so a later unrelated
    clause ("可能下周搬家") does not invalidate a present-tense fact.  Known
    topic names are removed first: "星河计划的里程碑" is a name, not a wish.
    """
    if _preference_like(attribute_key):
        return None
    clause = _value_clause(sentence, value)
    for name in topic_names or []:
        if name and len(name) >= 2:
            clause = clause.replace(name, '')
    if _ASPIRATION.search(clause):
        return 'aspiration_not_current_fact'
    if _UNCERTAINTY.search(clause):
        return 'uncertain_not_assertion'
    return None


def _negation_changed(value: str, sentence: str, *, action: str) -> bool:
    """Reject moving a predicate in or out of a negation without changing it."""
    if action == 'remove_value':
        return False
    normalized = _normalized_text(sentence)
    normalized = _CORRECTION_AT_START.sub('', normalized)
    literal = _normalized_text(value)
    value_negations = len(NEGATION.findall(_normalized_text(value)))
    if literal and literal in normalized:
        start = normalized.find(literal)
        prefix = _CORRECTION_AT_END.sub('', normalized[max(0, start - 8):start])
        if value_negations == 0 and NEGATION.search(prefix):
            return True
        if value_negations != len(NEGATION.findall(normalized[start:start + len(literal)])):
            return True
        return False
    units = _units(value)
    haystack = _units(sentence)
    if not units or not haystack:
        return False
    cursor, matched = 0, []
    for unit in units:
        found = -1
        for index in range(cursor, len(haystack)):
            if haystack[index] == unit:
                found = index
                break
        if found >= 0:
            matched.append(found)
            cursor = found + 1
    if not matched:
        return False
    window = haystack[max(0, matched[0] - 2):matched[-1] + 2]
    sentence_negations = len(NEGATION.findall(''.join(window)))
    if value_negations != sentence_negations:
        return True
    # A negation immediately before the matched predicate also flips it even
    # when the value's units are a strict subset of the sentence.
    for match in NEGATION.finditer(normalized):
        tail_units = _units(normalized[match.end():match.end() + 14])
        if units and tail_units[:len(units)] == units:
            return True
    return False


def _value_supported(value_text: str, quote: str, context: str, *,
                     action: str, target_topic_name: str | None,
                     known_topic_names: list[str] | None,
                     attribute_key: str | None = None,
                     conditions: list | None = None) -> str | None:
    """Verify value, relation direction, subject, negation, condition and mood.

    A value is only supported by a sentence that also preserves the source's
    necessary condition and does not turn a wish/plan/uncertain statement into
    a current fact.  Attribute semantics participate in that check.
    """
    segments = _segments(value_text)
    if not segments:
        return 'empty_value'
    other_names = [name for name in (known_topic_names or [])
                   if name and name != target_topic_name and len(name) >= 2]
    preference = bool(attribute_key and attribute_key.startswith('preference.'))
    for segment in segments:
        candidate = segment
        if preference:
            for framing in _PREFERENCE_FRAMING:
                if candidate.startswith(framing) and len(candidate) > len(framing):
                    candidate = candidate[len(framing):]
                    break
        supported = _supporting_sentences(candidate, quote, context)
        if not supported:
            return 'value_not_supported'
        subject_ok = False
        failure = None
        for sentence in supported:
            if target_topic_name:
                mentions_other = any(name in sentence for name in other_names)
                mentions_target = target_topic_name in sentence
                if mentions_other and not mentions_target:
                    continue
            if _negation_changed(candidate, sentence, action=action):
                return 'negation_changed_not_assertion'
            # A structured claim may retain the condition in its method or
            # preconditions field rather than repeat it in every leaf/task.
            qualifier_reason = _required_condition_reason(value_text, conditions, sentence)
            if qualifier_reason:
                failure = qualifier_reason
                continue
            modality_reason = _modality_reason(
                candidate, sentence, attribute_key,
                topic_names=[name for name in [target_topic_name, *other_names] if name])
            if modality_reason:
                failure = modality_reason
                continue
            subject_ok = True
            break
        if not subject_ok:
            return failure or 'subject_scope_mismatch'
    return None


_SENTENCE_BOUNDARY = '。！？!?；;\n'
_SENTENCE_TAIL = re.compile(r'[。！？!?；;\n]')
_ORDER_PAIR = re.compile(
    r'先\s*([^，。；;！!？?\n]{1,30}?)\s*(?:后|再)\s*([^，。；;！!？?\n]{1,30}?)(?=[，。；;！!？?\n]|$)')
_TEMPORARY_SCOPE = re.compile(
    r'(?:本题|本次|这次|此次|这一题|这个题|当前问题|本轮|这条消息|暂时|临时|just this time)',
    re.IGNORECASE)
# A correction often starts with "不对，" / "不是，" before the corrected
# clause.  That discourse marker is not a negation of the clause that follows.
_CORRECTION_MARKER = r'(?:不对|不是|错了|说错了|我错了|更正一下|更正|纠正一下|纠正)'
_CORRECTION_AT_START = re.compile(r'^' + _CORRECTION_MARKER + r'[，,：:\s]+')
_CORRECTION_AT_END = re.compile(_CORRECTION_MARKER + r'[，,：:\s]*$')

# Cross-sentence discourse scope.  A sentence such as "以下是假设。" governs the
# following sentences until an explicit return to reality.  These are framing
# cues, not a list of allowed fact sentences: an explicit reset ("其实",
# "实际上", "现实中" ...) starts an independent assertion.
_HYPOTHETICAL_FRAME = re.compile(
    r'(?:以下|下面|接下来)[^。！？!?\n]{0,24}(?:假设|假定|设想|假如|虚构|情景|场景|情境)'
    r'|(?:假设|假如|设想)(?:情景|场景|情况|情境)'
    r'|^(?:假设|假如|设想)[：:]\s*$')
_REPORTED_FRAME = re.compile(
    r'(?:以下|下面|接下来)[^。！？!?\n]{0,20}(?:转述|引用|复述|引述)'
    r'|(?:说|表示|指出|声称|告诉|转述|引用|复述)[：:]\s*$')
_NEGATION_FRAME = re.compile(
    r'(?:以下|下面|接下来)[^。！？!?\n]{0,24}'
    r'(?:不是事实|不成立|不是真的|不真实|均为假设|都是假设|纯属虚构|不是真实)')
_TEMPORARY_FRAME = re.compile(
    r'(?:以下|下面|接下来)[^。！？!?\n]{0,24}'
    r'(?:仅(?:为|供|限)?(?:本次|这次|示例|演示|说明)|只是(?:本次|这次|示例|演示)'
    r'|临时|暂时|仅供说明)')
_CONDITIONAL_FRAME = re.compile(
    r'^(?:如果|假如|假设|要是)[^，。！？!?\n]{1,24}[。！!：:]?$')
_SCOPE_RESET = re.compile(
    r'(?:但是|但|不过|其实|实际上|事实上|现实中|实际情况|真实(?:情况|说法|的)'
    r'|说回|回到|另外|顺便|对了|此后|后来|现在|我本人)')


def _frame_reason(sentence: str) -> str | None:
    if _REPORTED_FRAME.search(sentence):
        return 'reported_not_assertion'
    if _NEGATION_FRAME.search(sentence):
        return 'negated_not_assertion'
    if _HYPOTHETICAL_FRAME.search(sentence) or _CONDITIONAL_FRAME.search(sentence):
        return 'hypothetical_not_assertion'
    if _TEMPORARY_FRAME.search(sentence):
        return 'temporary_scope_not_durable'
    return None


def _prior_scope_reason(text: str, position: int) -> str | None:
    """Return the scope opened before ``position`` and not yet reset.

    Only explicit frames are inherited across sentence boundaries: a normal
    conditional sentence with a comma ("如果没有通过测试，就不能上线。") does
    not style an unrelated following sentence.  A short conditional fragment
    without a comma ("如果项目延期。") does, because the following sentence is
    the continuation of that condition.
    """
    if position <= 0:
        return None
    before = text[:position]
    last_reason, last_end = None, 0
    for match in re.finditer(r'[^。！？!?\n]+[。！？!?]?', before):
        sentence = match.group(0).strip()
        if not sentence:
            continue
        reason = _frame_reason(sentence)
        if reason is not None:
            last_reason, last_end = reason, match.end()
        elif last_reason is not None and _SCOPE_RESET.search(before[last_end:match.end()]):
            last_reason, last_end = None, 0
    if last_reason is None:
        return None
    if _SCOPE_RESET.search(before[last_end:]):
        return None
    return last_reason


def _sentence_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    """Return the character bounds of the sentence containing [start, end]."""
    left = 0
    for index in range(start - 1, -1, -1):
        if text[index] in _SENTENCE_BOUNDARY:
            left = index + 1
            break
    match = _SENTENCE_TAIL.search(text, end)
    right = match.end() if match else len(text)
    return left, right


def _sentence_at(text: str, start: int, end: int) -> str:
    """Return the complete sentence containing [start, end], including its tail."""
    left, right = _sentence_bounds(text, start, end)
    return text[left:right].strip()


# A verified excerpt may carry its support clause and an explicitly connected
# reason clause.  Clauses are the smallest unit whose topic/content can be
# checked without importing a neighbouring, possibly unextracted claim.
_CLAUSE_BOUNDARY = '，,；;。！？!?：:\n'


def clause_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    """Bounds of the clause(s) covering [start, end], delimiters excluded."""
    left = max(0, min(start, len(text)))
    right = max(left, min(end, len(text)))
    while left > 0 and text[left - 1] not in _CLAUSE_BOUNDARY:
        left -= 1
    while right < len(text) and text[right] not in _CLAUSE_BOUNDARY:
        right += 1
    return left, right


def clause_text_at(text: str, start: int, end: int) -> str:
    left, right = clause_bounds(text, start, end)
    return text[left:right].strip()


def adjacent_clause(text: str, left: int, right: int, direction: int):
    """Return (start, end) of the clause next to [left, right], or None."""
    if direction < 0:
        index = left - 1
        while index >= 0 and text[index] in _CLAUSE_BOUNDARY:
            index -= 1
        if index < 0:
            return None
        end = index + 1
        while index >= 0 and text[index] not in _CLAUSE_BOUNDARY:
            index -= 1
        return index + 1, end
    index = right
    while index < len(text) and text[index] in _CLAUSE_BOUNDARY:
        index += 1
    if index >= len(text):
        return None
    start = index
    while index < len(text) and text[index] not in _CLAUSE_BOUNDARY:
        index += 1
    return start, index


_REASON_CLAUSE = re.compile(r'^(?:因为|由于|鉴于|原因是|考虑到|缘于)')


def is_reason_clause(text: str) -> bool:
    return bool(_REASON_CLAUSE.match((text or '').strip()))


def _ordered_operands(text: str) -> list[tuple[str, str]]:
    pairs = []
    for match in _ORDER_PAIR.finditer(text or ''):
        left = normalize_name(match.group(1))
        right = normalize_name(match.group(2))
        if left and right:
            pairs.append((left, right))
    return pairs


def _order_changed(value: str, quote: str, source_text: str | None) -> bool:
    """Detect a literal reversal such as 先测试后上线 -> 先上线后测试.

    Character/token overlap cannot distinguish this from a paraphrase, so the
    server compares the operands on both sides of an explicit ordering marker.
    """
    source_pairs = _ordered_operands(source_text or quote)
    value_pairs = _ordered_operands(value)
    for source_left, source_right in source_pairs:
        for value_left, value_right in value_pairs:
            if value_left == source_right and value_right == source_left:
                return True
    return False


def support_validation_reason(value_text: str, quote: str, conditions: list | None = None,
                              *, action: str = 'create', source_text: str | None = None,
                              attribute_key: str | None = None,
                              target_topic_name: str | None = None,
                              known_topic_names: list[str] | None = None) -> str | None:
    """Verify value, conditions, subject, relation direction and negation.

    Character/token coverage is not sufficient: it cannot distinguish a
    reordered relation or a dropped negation.  A rendered value is split into
    independently verifiable segments, and each segment must be literally
    present or an order-preserving subset of one supporting sentence.  The
    quoted sentence must not name a different known topic than the target.
    Conditions are checked against the whole message, but each against one
    supporting sentence.  ``remove_value`` keeps its explicitly negated source
    span because the negation is the reason for removal.
    """
    value = (value_text or '').strip()
    span = (quote or '').strip()
    context = (source_text or span).strip()
    if not span:
        return 'missing_source_span'
    if not value:
        return 'empty_value'
    if _order_changed(value, span, source_text):
        return 'order_changed_not_assertion'
    for number in re.findall(r'\d[\d./:_-]*', value):
        if number not in span:
            return 'value_not_supported'
    value_reason = _value_supported(
        value, span, context, action=action, target_topic_name=target_topic_name,
        known_topic_names=known_topic_names, attribute_key=attribute_key,
        conditions=conditions)
    if value_reason:
        return value_reason
    for condition in conditions or []:
        text = _condition_text(condition).strip()
        if not text:
            continue
        supported_conditions = _condition_supported(text, context)
        if not supported_conditions:
            return 'condition_not_supported'
        if action != 'remove_value':
            for sentence in supported_conditions:
                if _negation_changed(text, sentence, action=action):
                    return 'condition_not_supported'
        position = context.find(text)
        if position >= 0 and _prior_scope_reason(context, position):
            return 'condition_not_supported'
    if attribute_key and attribute_key.startswith('preference.') and _TEMPORARY_SCOPE.search(context):
        return 'temporary_scope_not_durable'
    return None


def non_assertion_reason(quote: str, *, action: str = 'create', value_text: str = '',
                         source_text: str | None = None) -> str | None:
    """Reject a candidate whose quoted span is not a first-person statement.

    The extraction model is untrusted.  A question, a hypothetical, a
    third-party report, a reported statement, or a negated predicate must
    never become the owner's fact merely because its quote happens to be a
    literal source span.  Checks use the sentence around the quote in the
    complete message, so cropping a conditional or question down to its
    affirmative fragment does not turn it into a fact.  A removal operation is
    the one intentional negation.
    """
    text = (quote or '').strip()
    if not text:
        return None
    context = (source_text or text).strip()
    position = context.find(text)
    left, right = _sentence_bounds(context, position, position + len(text)) \
        if position >= 0 else (0, len(context))
    sentence = context[left:right].strip()
    # A framing sentence before the quote governs it across sentence
    # boundaries ("以下是假设。我的名字叫林舟。").
    prior = _prior_scope_reason(context, position) if position > 0 else None
    if prior:
        return prior
    if HYPOTHETICAL.search(sentence):
        return 'hypothetical_not_assertion'
    if REPORTED_SPEECH.search(sentence):
        return 'reported_not_assertion'
    if THIRD_PARTY.search(sentence):
        return 'third_party_not_assertion'
    if sentence.endswith(('?', '？')) or QUESTION_ASSERTION.search(sentence):
        return 'question_not_assertion'
    if action != 'remove_value':
        # Negation applies within the quote's own sentence.  A negative clause
        # in a previous sentence is a different assertion.
        prefix = context[max(left, position - 12):position] if position >= 0 else text
        prefix = _CORRECTION_AT_END.sub('', prefix)
        if NEGATION.search(prefix):
            return 'negated_not_assertion'
        negated_sentence = _CORRECTION_AT_START.sub('', sentence)
        if value_text and value_text in negated_sentence:
            value_position = negated_sentence.find(value_text)
            if NEGATION.search(negated_sentence[max(0, value_position - 10):value_position]):
                return 'negated_not_assertion'
        elif NEGATED_PREDICATE.search(negated_sentence) or (
                NEGATION.search(negated_sentence) and re.search(
                    r'(?:不|没|没有|并非|不是)(?:再|会|想|是|叫|在|用|喜欢|有)', negated_sentence)):
            return 'negated_not_assertion'
    return None


def correction_intent(text: str) -> bool:
    return bool(re.search(r'(?:不对|不是|其实是|更正|纠正|改成|改一下|应该是|已经改成|我改主意)', text or ''))


def removal_intent(text: str) -> bool:
    return bool(re.search(r'不再|不(?:再)?(?:使用|用)|停止|移除|删除|去掉|remove|no longer|stop using',
                          text or '', re.IGNORECASE))


def user_reported_completion(text: str) -> bool:
    return bool(re.search(r'(?:我|我们)(?:已经)?(?:完成|做完|搞定|上线|提交)了?', text or ''))


def _day_start(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=UTC)


def _day_end(value: date) -> datetime:
    return datetime.combine(value + timedelta(days=1), time.min, tzinfo=UTC)


_VALIDITY_DATE = re.compile(r'(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?')
_VALIDITY_FILLER = re.compile(
    r'\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?'
    r'|这个月|本月|下个月|有效期至|有效至|有效期|从|自|到|至|截止|开始生效|生效'
    r'|到期|失效|结束|开始|起|止|前|底|初')


def _is_validity_clause(text: str) -> bool:
    """True when a clause is only a date/validity phrase, not a new claim."""
    residual = _VALIDITY_FILLER.sub('', text or '')
    return not _units(residual)


def claim_validity_text(text: str, quote: str) -> str:
    """Return the claim clause plus adjacent validity-only clauses.

    Validity belongs to the claim at its own source position.  A date in a
    neighbouring sentence is not inherited: for "本月按这个规则处理。我的名字
    叫林舟。" only the first claim is monthly.  Within the same sentence, a
    pure adjacent phrase ("，有效期至…", "从…开始生效，") is an explicit
    adjunct and may be included.  When the scope is not provable, the caller
    sees no date and rejects a model-supplied one.
    """
    source = text or ''
    needle = (quote or '').strip()
    position = source.find(needle) if needle else -1
    if position < 0:
        return needle
    left, right = clause_bounds(source, position, position + len(needle))
    sentence_left, sentence_right = _sentence_bounds(
        source, position, position + len(needle))
    while left > sentence_left:
        previous = adjacent_clause(source, left, right, -1)
        if previous is None or previous[0] < sentence_left:
            break
        if not _is_validity_clause(source[previous[0]:previous[1]]):
            break
        left = previous[0]
    while right < sentence_right:
        following = adjacent_clause(source, left, right, 1)
        if following is None or following[0] >= sentence_right:
            break
        if not _is_validity_clause(source[following[0]:following[1]]):
            break
        right = following[1]
    return source[left:right]


def parse_validity(text: str, recorded_at: datetime) -> tuple[datetime | None, datetime | None, list[str]]:
    """Parse only explicit validity.  Ambiguous relative phrases are reported.

    The application stores message timestamps in UTC.  A known deployment
    timezone could refine "this month"; absent one, the recorded UTC month is
    used and the assumption is surfaced as a condition.
    """
    notes: list[str] = []
    valid_from = valid_to = None
    if not text:
        return None, None, notes
    iso = re.compile(r'(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?')
    matches = []
    for match in iso.finditer(text):
        try:
            matches.append((match.start(), match.end(),
                            date(int(match.group(1)), int(match.group(2)), int(match.group(3)))))
        except ValueError:
            continue
    for start, end, value in matches:
        prefix = text[max(0, start - 6):start]
        suffix = text[end:end + 10]
        if re.search(r'(?:到|至|截止|有效期至|有效至|until)\s*$', prefix, re.IGNORECASE):
            valid_to = _day_end(value)
        elif re.search(r'(?:从|自|开始|since)\s*$', prefix, re.IGNORECASE):
            valid_from = _day_start(value)
        elif re.search(r'\s*(?:开始生效|起生效|开始|起|生效)', suffix):
            valid_from = _day_start(value)
        elif re.search(r'\s*(?:到期|截止|失效|结束)', suffix):
            valid_to = _day_end(value)
    if re.search(r'这个月|本月', text):
        base = recorded_at.astimezone(UTC) if recorded_at.tzinfo else recorded_at.replace(tzinfo=UTC)
        valid_from = datetime(base.year, base.month, 1, tzinfo=UTC)
        valid_to = datetime(base.year + (1 if base.month == 12 else 0), 1 if base.month == 12 else base.month + 1, 1, tzinfo=UTC)
        notes.append('相对时间按消息接收时的 UTC 月份解释')
    if re.search(r'下个月', text):
        notes.append('“下个月”未给出明确结束日，未自动生成有效期')
    if valid_from and valid_to and valid_to <= valid_from:
        notes.append('有效期起止不明确，未自动采用')
        return None, None, notes
    return valid_from, valid_to, notes


def _validity_day_matches(supplied: datetime, parsed: datetime, *, end: bool) -> bool:
    """Same verified calendar day, or the exact server boundary.

    Source parsing is day-granular; a model may express the last day as its
    start, noon or the exclusive next-day boundary.  The calendar day must
    still be the one the source states, so an arbitrary 2099 date fails.
    """
    if supplied == parsed:
        return True
    boundary = parsed - timedelta(days=1) if end else parsed
    return supplied.date() == boundary.date()


def verify_validity(supplied_from: datetime | None, supplied_to: datetime | None,
                    parsed_from: datetime | None, parsed_to: datetime | None
                    ) -> tuple[str | None, datetime | None, datetime | None]:
    """Verify model-supplied validity against source-parsed validity.

    The model may leave dates empty (the server parses the source) or repeat
    the day the source states.  It may not invent a date, extend a relative
    period to "2099", or supply only the side the source does not support.
    The returned values always come from the server parser.
    """
    if supplied_from is None and supplied_to is None:
        return None, parsed_from, parsed_to
    if parsed_from is None and parsed_to is None:
        return 'validity_not_supported', None, None
    if supplied_from is not None and parsed_from is None:
        return 'validity_from_not_supported', None, None
    if supplied_to is not None and parsed_to is None:
        return 'validity_to_not_supported', None, None
    if supplied_from is not None and not _validity_day_matches(
            supplied_from, parsed_from, end=False):
        return 'validity_from_not_supported', None, None
    if supplied_to is not None and not _validity_day_matches(
            supplied_to, parsed_to, end=True):
        return 'validity_to_not_supported', None, None
    return None, parsed_from, parsed_to


def canon(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str)


def sha(value: str) -> str:
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def scope_signature(conditions: list, valid_from: datetime | None, valid_to: datetime | None) -> str:
    normalized = []
    for item in conditions or []:
        if isinstance(item, dict):
            normalized.append({str(key): str(value)[:300] for key, value in sorted(item.items())})
        else:
            normalized.append(str(item)[:300])
    return sha(canon(dict(conditions=normalized,
        valid_from=valid_from.isoformat() if valid_from else None,
        valid_to=valid_to.isoformat() if valid_to else None)))


def identity_hash(owner_id, topic_id, attribute_key: str, identity_key: str, signature: str) -> str:
    return sha(canon(dict(owner=str(owner_id), topic=str(topic_id) if topic_id else 'global',
        attribute=attribute_key, identity=identity_key, scope=signature)))


def infer_identity(attribute_key: str, assertion_kind: str, value_text: str, source_seq: int) -> str:
    if assertion_kind == 'event' or attribute_key == 'event.occurred':
        return 'event:' + str(source_seq) + ':' + sha(value_text)[:12]
    if attribute_key == 'experience.method':
        return 'experience:' + sha(value_text)[:20]
    if attribute_key.startswith('project.'):
        return 'project'
    return 'self'


def concept_identity(attribute_key: str, assertion_kind: str, value_text: str,
                     source_seq: int) -> str:
    """Server-owned item identity; model supplied identity is never trusted.

    Single-valued concepts are identified by their canonical attribute, so a
    model renaming ``self`` to ``user_name`` cannot create a second live item.
    Events and experiences remain occurrence/value scoped because several of
    them legitimately coexist.  The deletion barrier additionally uses the
    source sequence boundary, which covers changed conditions and paraphrases.
    """
    if assertion_kind == 'event' or attribute_key == 'event.occurred':
        return 'event:' + str(source_seq) + ':' + sha(value_text)[:12]
    if attribute_key == 'experience.method':
        return 'experience:' + sha(value_text)[:20]
    return 'concept:' + attribute_key


def bounded_text(value: str, limit: int = 600) -> str:
    text = (value or '').strip()
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', text)
    if len(text) > limit:
        text = text[:limit].rstrip() + '…'
    return text


def is_future(start: datetime | None, reference: datetime) -> bool:
    return bool(start and start > reference)


def is_expired(end: datetime | None, reference: datetime) -> bool:
    return bool(end and end <= reference)
