"""A paired turn's exclusive, monotonic stage times and retry checkpoint."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class HandoffClock:
    phase: str | None = "startup"
    since: float = field(default_factory=time.monotonic)
    durations: dict[str, float] = field(default_factory=dict)
    deadline: float | None = None

    def switch(self, phase: str | None, *, timeout: float | None = None) -> None:
        if self.phase == phase:
            return
        now = time.monotonic()
        if self.phase is not None:
            self.durations[self.phase] = self.durations.get(self.phase, 0) + now - self.since
        self.since = now
        self.phase = phase
        self.deadline = now + timeout if timeout is not None else None

    def read(self) -> dict[str, Any]:
        now = time.monotonic()
        seconds = self.durations.copy()
        if self.phase is not None:
            seconds[self.phase] = seconds.get(self.phase, 0) + now - self.since
        return {
            "phase": self.phase,
            "durations_ms": {key: round(value * 1000) for key, value in seconds.items()},
            "elapsed_ms": round(sum(seconds.values()) * 1000),
            "approval_ms": (
                None if self.deadline is None else max(0, round((self.deadline - now) * 1000))
            ),
        }


@dataclass(frozen=True)
class ReviewCheckpoint:
    """Only an identity, never another copy of the patch or the conversation."""

    project: str
    author: str
    head: str
    revision: str
    paths: tuple[str, ...]
    reason: str
