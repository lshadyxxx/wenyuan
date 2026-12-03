"""Pure memory policy: sensitive screening, scope and idempotency boundaries."""
from datetime import UTC, datetime
from uuid import uuid4

from app.modules.attachments.contracts import question_digest
from app.modules.memory import policy


def test_sensitive_screening_redacts_and_reports_without_storing_body():
    text = '我的手机号是 13800138000，密码是 hunter2'
    findings = policy.screen_sensitive(text)
    assert any(item['kind'] == 'password' for item in findings)
    redacted, rows = policy.redact_sensitive(text)
    assert 'hunter2' not in redacted
    assert '【已屏蔽敏感内容】' in redacted
    assert rows


def test_attribute_aliases_and_controlled_extension():
    key, definition, extension = policy.normalize_attribute('姓名')
    assert (key, extension, definition['value_type']) == ('profile.name', False, 'text')
    key, definition, extension = policy.normalize_attribute('穿衣尺码')
    assert key.startswith('custom.') and extension and definition['update_policy'] == 'append'
    restricted, _, _ = policy.normalize_attribute('system role permission')
    assert 'permission' not in restricted and restricted.startswith('custom.fact-')


def test_explicit_validity_is_not_invented_from_relative_words():
    start, end, notes = policy.parse_validity('这个月项目目标是完成上新', datetime(2026, 11, 10, tzinfo=UTC))
    assert start and end and start.month == 11 and end.month == 12
    assert notes
    start, end, notes = policy.parse_validity('最近项目有变化', datetime(2026, 11, 10, tzinfo=UTC))
    assert start is None and end is None


def test_identity_distinguishes_owner_and_scope():
    owner, other = uuid4(), uuid4()
    first = policy.identity_hash(owner, None, 'profile.name', 'self', policy.scope_signature([], None, None))
    second = policy.identity_hash(other, None, 'profile.name', 'self', policy.scope_signature([], None, None))
    assert first != second


def test_question_digest_includes_memory_topic_selection():
    topic_a, topic_b = uuid4(), uuid4()
    base = dict(question='继续这个项目', knowledge_base_ids=[], attachment_ids=[])
    assert question_digest(**base) != question_digest(**base, memory_topic_id=topic_a)
    assert question_digest(**base, memory_topic_id=topic_a) != question_digest(**base, memory_topic_id=topic_b)
    assert question_digest(**base) != question_digest(**base, clear_memory_topic=True)


def test_sensitive_categories_cover_identity_health_and_credentials():
    for text, kind in (
        ('我的身份证是 110101199001011234', 'id_card'),
        ('我的银行卡是 6222 0202 0202 0202', 'bank_card'),
        ('验证码是 123456', 'verification_code'),
        ('帮我记住 api_key 是 sk-abcdefgh12345678', 'api_key'),
        ('我确诊了糖尿病', 'health'),
    ):
        findings = policy.screen_sensitive(text)
        assert findings and findings[0]['kind'] in (kind, 'sensitive'), text
    assert policy.screen_sensitive('今天开会讨论项目进度') == []


def test_explicit_remember_and_reason_intents_are_narrow():
    assert policy.explicit_remember('请记住：我的姓名是林舟')
    assert policy.explicit_remember('remember my name')
    assert not policy.explicit_remember('我记住了这个知识点')
    assert policy.history_intent('之前为什么这么决定？')
    assert not policy.history_intent('接下来怎么做？')
    assert policy.cross_topic_intent('其他项目都怎么安排的？')
    assert policy.ambiguous_topic_reference('上次那个项目怎么样？')
    assert not policy.ambiguous_topic_reference('问源项目怎么样？')
    assert policy.correction_intent('不对，应该是林舟')
    assert policy.user_reported_completion('我完成了这个项目')


def test_explicit_validity_boundaries_and_ambiguous_relative_time():
    start, end, notes = policy.parse_validity(
        '从2026-01-01到2026-02-01有效', datetime(2026, 3, 1, tzinfo=UTC))
    assert start == datetime(2026, 1, 1, tzinfo=UTC)
    assert end == datetime(2026, 2, 2, tzinfo=UTC)
    assert notes == []
    start, end, notes = policy.parse_validity(
        '下个月开始执行', datetime(2026, 3, 1, tzinfo=UTC))
    assert start is None and end is None
    assert any('下个月' in note for note in notes)
    start, end, notes = policy.parse_validity(
        '从2026-02-01到2026-01-01', datetime(2026, 3, 1, tzinfo=UTC))
    assert start is None and end is None and notes


def test_scope_identity_distinguishes_topic_and_conditions():
    owner = uuid4()
    topic_a, topic_b = uuid4(), uuid4()
    base = policy.scope_signature([], None, None)
    assert policy.identity_hash(owner, None, 'profile.name', 'self', base) != \
        policy.identity_hash(owner, topic_a, 'profile.name', 'self', base)
    assert policy.identity_hash(owner, topic_a, 'profile.name', 'self', base) != \
        policy.identity_hash(owner, topic_b, 'profile.name', 'self', base)
    with_condition = policy.scope_signature([{'when': '工作'}], None, None)
    assert policy.identity_hash(owner, None, 'profile.name', 'self', base) != \
        policy.identity_hash(owner, None, 'profile.name', 'self', with_condition)


def test_inferred_identity_keeps_events_and_experiences_distinct():
    assert policy.infer_identity('event.occurred', 'event', '发布', 1) != \
        policy.infer_identity('event.occurred', 'event', '发布', 2)
    assert policy.infer_identity('experience.method', 'experience', '方法 A', 1) != \
        policy.infer_identity('experience.method', 'experience', '方法 B', 1)
    assert policy.infer_identity('profile.name', 'fact', '林舟', 1) == 'self'


def test_personal_reference_guard_is_about_the_user_not_any_word():
    assert policy.personal_reference('我叫什么？')
    assert policy.personal_reference('我的姓名是什么')
    assert policy.personal_reference('我喜欢什么风格')
    assert not policy.personal_reference('退货需要什么材料？')
    assert not policy.personal_reference('这个项目怎么安排？')


def test_non_assertion_guard_rejects_questions_hypotheticals_and_third_parties():
    assert policy.non_assertion_reason('项目目标是什么？') == 'question_not_assertion'
    assert policy.non_assertion_reason('我的名字是什么') == 'question_not_assertion'
    assert policy.non_assertion_reason('如果项目决定用 Rust。') == 'hypothetical_not_assertion'
    assert policy.non_assertion_reason('假设我们下周上线') == 'hypothetical_not_assertion'
    assert policy.non_assertion_reason('他说项目决定用 Rust。') == 'reported_not_assertion'
    assert policy.non_assertion_reason('同事建议换成 Vue。') == 'third_party_not_assertion'
    assert policy.non_assertion_reason('我朋友叫林舟。') == 'third_party_not_assertion'
    # First-person assertions remain eligible; the guard is not a general
    # content filter.
    assert policy.non_assertion_reason('我叫林舟。') is None
    assert policy.non_assertion_reason('我决定用 FastAPI。') is None
