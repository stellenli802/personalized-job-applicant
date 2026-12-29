from __future__ import annotations

from app.models import ApplicationState

ALLOWED_TRANSITIONS: dict[ApplicationState, set[ApplicationState]] = {
    ApplicationState.DISCOVERED: {ApplicationState.SELECTED, ApplicationState.REJECTED},
    ApplicationState.SELECTED: {
        ApplicationState.APPLICATION_OPENED,
        ApplicationState.REJECTED,
        ApplicationState.FAILED,
    },
    ApplicationState.APPLICATION_OPENED: {
        ApplicationState.FILLED,
        ApplicationState.NEEDS_USER_INPUT,
        ApplicationState.FAILED,
    },
    ApplicationState.FILLED: {
        ApplicationState.NEEDS_USER_INPUT,
        ApplicationState.REVIEW_READY,
        ApplicationState.FAILED,
    },
    ApplicationState.NEEDS_USER_INPUT: {
        ApplicationState.FILLED,
        ApplicationState.REVIEW_READY,
        ApplicationState.REJECTED,
    },
    ApplicationState.REVIEW_READY: {
        ApplicationState.APPROVED,
        ApplicationState.NEEDS_USER_INPUT,
        ApplicationState.REJECTED,
    },
    ApplicationState.APPROVED: {
        ApplicationState.SUBMITTED,
        ApplicationState.REVIEW_READY,
        ApplicationState.FAILED,
    },
    ApplicationState.SUBMITTED: {ApplicationState.CONFIRMED, ApplicationState.FAILED},
    ApplicationState.CONFIRMED: set(),
    ApplicationState.REJECTED: set(),
    ApplicationState.FAILED: {
        ApplicationState.SELECTED,
        ApplicationState.APPLICATION_OPENED,
        ApplicationState.REJECTED,
    },
}


class InvalidTransition(ValueError):
    pass


def validate_transition(current: ApplicationState, target: ApplicationState) -> None:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidTransition(f"Cannot transition from {current.value} to {target.value}")
