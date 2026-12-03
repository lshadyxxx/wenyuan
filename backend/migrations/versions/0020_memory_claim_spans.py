"""Deletion claim spans and canonical concept identities.

0020 adds the non-body ``claim_spans`` coordinates used to distinguish a
deleted event/experience occurrence from a different claim in the same old
message, and to keep source-excerpt expansion away from deleted regions.  It
also backfills spans for existing tombstones from their surviving support rows
(source ids survive body erasure; coordinates do not) and rekeys live items
created under the pre-``concept:`` identity scheme.

The rekey is deliberately conservative: only live single-valued items are
touched, and any group that already contains a canonical identity or more than
one legacy candidate is left unchanged.  Colliding legacy rows are never
merged.
"""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0020_memory_claim_spans'
down_revision = '0019_memory_cleanup_proof'
branch_labels = depends_on = None

JSON_VALUE = JSONB().with_variant(sa.JSON(), 'sqlite')


def _canon(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      default=str)


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def _dt_iso(value):
    if not value or not isinstance(value, str):
        return value or None
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (ValueError, TypeError):
        return value
    stamp = stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp.astimezone(UTC)
    return stamp.isoformat()


def _scope_signature(scope) -> str:
    scope = scope or {}
    normalized = []
    for item in scope.get('conditions') or []:
        if isinstance(item, dict):
            normalized.append({str(key): str(value)[:300] for key, value in sorted(item.items())})
        else:
            normalized.append(str(item)[:300])
    return _sha(_canon(dict(conditions=normalized,
        valid_from=_dt_iso(scope.get('valid_from')),
        valid_to=_dt_iso(scope.get('valid_to')))))


def _identity_hash(owner_id, topic_id, attribute_key, identity_key, signature) -> str:
    return _sha(_canon(dict(owner=str(owner_id),
        topic=str(topic_id) if topic_id else 'global', attribute=attribute_key,
        identity=identity_key, scope=signature)))


def _backfill_claim_spans(bind) -> None:
    bind.execute(sa.text("""
        UPDATE memory_tombstones AS t
        SET claim_spans = COALESCE((
            SELECT jsonb_agg(jsonb_build_object(
                'source_id', s.source_id::text,
                'source_seq', s.source_seq,
                'span_start', s.span_start,
                'span_end', s.span_end))
            FROM memory_revisions AS r
            JOIN memory_revision_supports AS s ON s.revision_id = r.id
            WHERE r.item_id = t.item_id
        ), '[]'::jsonb)
        WHERE t.claim_spans = '[]'::jsonb
    """))


def _rekey_live_items(bind) -> None:
    rows = bind.execute(sa.text("""
        SELECT id, owner_id, topic_id, attribute_key, assertion_kind, identity_key,
               normalized_scope
        FROM memory_items
        WHERE deleted_at IS NULL
    """)).mappings().all()
    groups = {}
    for row in rows:
        # Mirror concept_identity(): occurrence identities are event-kind or
        # the two occurrence attributes.  An experience.method row whose
        # assertion_kind is not 'experience' is still an occurrence and must
        # not be rekeyed as a single-valued concept.
        if (row['assertion_kind'] in ('event', 'experience')
                or row['attribute_key'] in ('event.occurred', 'experience.method')):
            continue
        signature = _scope_signature(row['normalized_scope'])
        key = (str(row['owner_id']), str(row['topic_id']) if row['topic_id'] else 'global',
               row['attribute_key'], signature)
        groups.setdefault(key, []).append(row)
    for (owner, topic, attribute, signature), members in groups.items():
        canonical = 'concept:' + attribute
        if any(row['identity_key'] == canonical for row in members):
            # A canonical row already exists in this exact scope; leave every
            # legacy row untouched rather than merging identities.
            continue
        if len(members) != 1:
            continue
        row = members[0]
        if row['identity_key'] == canonical:
            continue
        target_hash = _identity_hash(owner, None if topic == 'global' else topic,
                                     attribute, canonical, signature)
        bind.execute(sa.text("""
            UPDATE memory_items
            SET identity_key = :identity_key, identity_hash = :identity_hash,
                updated_at = now()
            WHERE id = :id
        """), {'identity_key': canonical, 'identity_hash': target_hash, 'id': row['id']})


def upgrade():
    op.add_column('memory_tombstones',
                  sa.Column('claim_spans', JSON_VALUE, nullable=False,
                            server_default=sa.text("'[]'")))
    bind = op.get_bind()
    if bind.dialect.name != 'postgresql':
        return
    _backfill_claim_spans(bind)
    _rekey_live_items(bind)


def downgrade():
    # The canonical identities and deletion coordinates are irreversible: the
    # legacy identity text was model-supplied and the erased spans cannot be
    # reconstructed.  Downgrade removes only the schema addition; 0019 still
    # refuses to drop proof/data below the cleanup boundary.
    op.drop_column('memory_tombstones', 'claim_spans')
