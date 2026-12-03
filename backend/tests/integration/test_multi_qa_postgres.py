"""Replay multi-KB boundaries on disposable real PostgreSQL schemas."""
from support.generations_postgres import world
from support import scenarios_multi_qa as scenarios


def test_joint_scope_and_switch_postgres(world, tmp_path):
    scenarios.joint_scope_ranking_provenance_and_switch_keeps_history(world, tmp_path)


def test_scope_set_idempotence_postgres(world, tmp_path):
    scenarios.scope_is_set_for_idempotence_and_rejects_every_invalid_member(world, tmp_path)


def test_keyset_pagination_postgres(world, tmp_path):
    scenarios.session_and_message_keyset_pagination_and_workspace_filter(world, tmp_path)


def test_success_history_postgres(world, tmp_path):
    scenarios.history_recent_twelve_successes_is_not_current_evidence(world, tmp_path)
