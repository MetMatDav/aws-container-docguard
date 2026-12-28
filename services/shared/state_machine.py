"""Strict job state machine enforcing actor separation (api, worker, human)."""

from __future__ import annotations

from typing import Literal

from services.shared.models import JobStatus

ActorType = Literal["api", "worker", "human"]

ALLOWED_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.QUEUED: frozenset({JobStatus.PROCESSING, JobStatus.FAILED}),
    JobStatus.PROCESSING: frozenset(
        {
            JobStatus.APPROVED_AUTO,
            JobStatus.NEEDS_REVIEW,
            JobStatus.FAILED,
            # Allowed when a Spot-interrupted worker releases a job back to the queue.
            JobStatus.QUEUED,
        }
    ),
    JobStatus.APPROVED_AUTO: frozenset(),
    JobStatus.NEEDS_REVIEW: frozenset({JobStatus.APPROVED_HUMAN, JobStatus.REJECTED}),
    JobStatus.APPROVED_HUMAN: frozenset(),
    JobStatus.REJECTED: frozenset(),
    JobStatus.FAILED: frozenset({JobStatus.QUEUED}),
}

AUTOMATED_TARGET_STATES: frozenset[JobStatus] = frozenset(
    {
        JobStatus.QUEUED,
        JobStatus.PROCESSING,
        JobStatus.APPROVED_AUTO,
        JobStatus.NEEDS_REVIEW,
        JobStatus.FAILED,
    }
)

HUMAN_ONLY_TARGET_STATES: frozenset[JobStatus] = frozenset(
    {
        JobStatus.APPROVED_HUMAN,
        JobStatus.REJECTED,
    }
)


class InvalidStateTransitionError(ValueError):
    """Raised when a job state transition violates graph or actor trust boundaries."""


def can_transition(
    current: JobStatus,
    target: JobStatus,
    *,
    actor: ActorType,
) -> bool:
    """Return True if transitioning from current to target is permitted for actor."""
    if target not in ALLOWED_TRANSITIONS[current]:
        return False

    if actor == "worker":
        return target in AUTOMATED_TARGET_STATES

    if actor == "human":
        return target in HUMAN_ONLY_TARGET_STATES

    if actor == "api":
        # The API creates QUEUED jobs or replays FAILED jobs; human review uses actor="human".
        return target == JobStatus.QUEUED

    return False


def assert_transition(
    current: JobStatus,
    target: JobStatus,
    *,
    actor: ActorType,
) -> None:
    """Raise InvalidStateTransitionError when a state transition is forbidden."""
    if not can_transition(current, target, actor=actor):
        raise InvalidStateTransitionError(
            f"Forbidden transition {current.value} -> {target.value} for actor '{actor}'"
        )
