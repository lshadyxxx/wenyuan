"""Delivery port; persisted Outbox state remains the execution authority."""
from typing import Protocol


class TaskPublisher(Protocol):
    def publish(self, name: str, step_id: str, delivery_id: str) -> None: ...
