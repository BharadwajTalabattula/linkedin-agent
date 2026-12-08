import pytest

from app.controller.pipeline import (
    ALLOWED_TRANSITIONS,
    PipelineError,
    validate_transition,
)


def test_valid_pipeline_state_transitions():
    for current, targets in ALLOWED_TRANSITIONS.items():
        for target in targets:
            validate_transition(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        ("generating", "approved"),
        ("awaiting_approval", "posted"),
        ("posted", "generating"),
        ("rejected", "regenerating"),
    ],
)
def test_invalid_pipeline_state_transition_is_rejected(current, target):
    with pytest.raises(PipelineError, match="Invalid state transition"):
        validate_transition(current, target)

