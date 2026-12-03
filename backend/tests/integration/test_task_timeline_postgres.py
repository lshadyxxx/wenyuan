"""Reuse public-path scenarios on a disposable real PostgreSQL schema."""
from support.generations_postgres import world
from support import scenarios_task_timeline as scenarios


def test_real_postgres_stage_counts(world):
    scenarios.real_execution_counts_are_persisted_and_linked_to_the_published_generation(world)


def test_real_postgres_retry_history(world):
    scenarios.failed_storage_keeps_old_draft_and_retry_has_a_new_correlated_execution(world)


def test_real_postgres_fencing(world):
    scenarios.expired_worker_cannot_rewrite_stage_evidence_or_publish(world)


def test_real_postgres_wait_continuation(world):
    scenarios.wait_timeout_is_paused_and_continuation_reuses_the_remote_task(world)


def test_real_postgres_recovered_normal_poll(world):
    scenarios.normal_poll_after_successful_recovery_does_not_link_an_older_failure(world)
