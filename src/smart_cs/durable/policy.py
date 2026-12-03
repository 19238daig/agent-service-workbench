"""Admission and queue deadlines shared by the API and workers."""
import os
from dataclasses import dataclass
from datetime import timedelta

from smart_cs.db.models import utcnow


@dataclass(frozen=True)
class QueuePolicy:
    max_active_per_user: int = 2
    max_queued: int = 8
    max_queue_seconds: int = 60

    def __post_init__(self):
        if min(self.max_active_per_user, self.max_queued, self.max_queue_seconds) < 1:
            raise ValueError('Queue limits must be positive')

    @classmethod
    def configured(cls):
        return cls(
            max_active_per_user=int(os.getenv('RUN_MAX_ACTIVE_PER_USER', '2')),
            max_queued=int(os.getenv('RUN_MAX_QUEUED', '8')),
            max_queue_seconds=int(os.getenv('RUN_MAX_QUEUE_SECONDS', '60')),
        )

    def cutoff(self):
        return utcnow() - timedelta(seconds=self.max_queue_seconds)
