"""
In-process tracker for long-running ingestion jobs.

Replaces the original's approach of redirecting `sys.stdout` into a StringIO
during the request and stuffing the captured lines into the Flask session -
which, since Flask's default session is a signed client-side cookie with a
~4KB ceiling, silently truncated on any sizeable Populate Companies run and
rode along on every subsequent request.

Deliberately in-process (a dict, no Redis/Celery): this is a single-user local
admin tool, and job state is only meaningful for the lifetime of the server
that's doing the work.
"""

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class JobState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass
class JobEvent:
    message: str
    level: str = "info"  # info | success | warning | error
    at: datetime = field(default_factory=datetime.now)


@dataclass
class Job:
    id: str
    title: str
    state: JobState = JobState.PENDING
    total: int = 0
    completed: int = 0
    events: list[JobEvent] = field(default_factory=list)
    summary: dict = field(default_factory=dict)
    error: str | None = None
    started_at: datetime = field(default_factory=datetime.now)
    finished_at: datetime | None = None
    # What the job is doing, for a caller that must not start the same work
    # twice at once - see `JobRegistry.running`. None for jobs that don't care.
    key: str | None = None

    @property
    def is_terminal(self) -> bool:
        return self.state in (JobState.SUCCEEDED, JobState.FAILED)

    @property
    def percent(self) -> int:
        if self.total <= 0:
            return 100 if self.is_terminal else 0
        return min(100, round(self.completed / self.total * 100))

    def log(self, message: str, level: str = "info") -> None:
        self.events.append(JobEvent(message, level))

    def finish(self, state: JobState, error: str | None = None) -> None:
        self.state = state
        self.error = error
        self.finished_at = datetime.now()


class JobRegistry:
    """Keeps the most recent `max_jobs` jobs; older ones are evicted."""

    def __init__(self, max_jobs: int = 25):
        self._jobs: dict[str, Job] = {}
        self._max_jobs = max_jobs

    def create(self, title: str, total: int = 0, key: str | None = None) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], title=title, total=total, key=key)
        self._jobs[job.id] = job
        while len(self._jobs) > self._max_jobs:
            self._jobs.pop(next(iter(self._jobs)))
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def running(self, key: str) -> Job | None:
        """The unfinished job doing `key`, if one is still under way."""
        return next((job for job in self._jobs.values() if job.key == key and not job.is_terminal), None)

    def recent(self, limit: int = 5) -> list[Job]:
        return sorted(self._jobs.values(), key=lambda j: j.started_at, reverse=True)[:limit]


registry = JobRegistry()


def run_in_background(coro) -> None:
    """Fire-and-forget a coroutine; the job object carries success/failure."""
    asyncio.get_running_loop().create_task(coro)
