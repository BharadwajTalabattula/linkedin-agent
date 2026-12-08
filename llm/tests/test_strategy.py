from uuid import uuid4

import pytest

from app.agents.strategy import (
    FULL_SEQUENCE,
    IntentClassification,
    StrategyContext,
    _map_intent,
)


@pytest.mark.parametrize(
    ("intent", "image_is_fine", "expected"),
    [
        ("image_only", False, ["image"]),
        ("draft_only", True, ["draft"]),
        ("draft_only", False, ["draft", "image"]),
        ("new_topics", False, FULL_SEQUENCE),
        ("full_restart", False, FULL_SEQUENCE),
    ],
)
def test_feedback_intent_maps_to_expected_steps(intent, image_is_fine, expected):
    context = StrategyContext(
        trigger="regenerate",
        post_id=uuid4(),
        rating=3,
        feedback="please revise",
    )
    steps, reason, params = _map_intent(
        IntentClassification(intent=intent, image_is_fine=image_is_fine),
        {"history": [], "feedback": []},
        context,
    )

    assert steps == expected
    assert reason
    assert params["rating"] == 3


def test_other_topic_excludes_recent_topics_and_uses_existing_ranking():
    context = StrategyContext(
        trigger="regenerate",
        post_id=uuid4(),
        rating=4,
        feedback="use another topic",
    )
    steps, _, params = _map_intent(
        IntentClassification(intent="other_topic"),
        {
            "feedback": [],
            "history": [{"topic": "Python releases"}, {"topic": "Cloud security"}],
        },
        context,
    )

    assert steps == ["draft", "image"]
    assert params["pick_next_ranked"] is True
    assert params["exclude_topics"] == ["Python releases", "Cloud security"]

