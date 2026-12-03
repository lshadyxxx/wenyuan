"""Lease ownership and heartbeats around one bounded business operation."""
from threading import Event, Thread
from uuid import UUID, uuid4
from app.modules.tasks.durable import claim_step, heartbeat


def execute_leased(engine, settings, step_id, operation):
    stop, pulse = Event(), None
    try:
        owner, step_uuid = str(uuid4()), UUID(step_id)
        epoch = claim_step(engine, step_uuid, owner, settings.task_lease_seconds)
        if epoch is None:
            return

        def keep_lease():
            while not stop.wait(settings.task_heartbeat_seconds):
                try:
                    if not heartbeat(engine, step_uuid, owner, epoch, settings.task_lease_seconds):
                        return
                except Exception:
                    return

        pulse = Thread(target=keep_lease, daemon=True)
        pulse.start()
        operation(step_uuid, owner, epoch)
    finally:
        stop.set()
        if pulse:
            pulse.join(timeout=1)
