from itertools import pairwise

import pytest

from app.models import ApplicationState
from app.state_machine import InvalidTransition, validate_transition


def test_happy_path_transitions() -> None:
    path = [
        ApplicationState.DISCOVERED,
        ApplicationState.SELECTED,
        ApplicationState.APPLICATION_OPENED,
        ApplicationState.FILLED,
        ApplicationState.REVIEW_READY,
        ApplicationState.APPROVED,
        ApplicationState.SUBMITTED,
        ApplicationState.CONFIRMED,
    ]
    for current, target in pairwise(path):
        validate_transition(current, target)


def test_submission_requires_approval() -> None:
    with pytest.raises(InvalidTransition):
        validate_transition(ApplicationState.REVIEW_READY, ApplicationState.SUBMITTED)
