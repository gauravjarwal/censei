"""The live eval's own arithmetic. A wrong budget costs real money."""

import pytest
from evals.live import cost_of


@pytest.mark.parametrize(
    ("usage", "cost"),
    [
        ({"cost_usd": 0.002, "model": "claude-haiku-5-5", "model_calls": 3}, 0.002),
        ({"cost_usd": None, "model": "claude-haiku-5-5", "model_calls": 3}, 0.5),
        ({"cost_usd": None, "model": None, "model_calls": 0}, 0),
        ({"cost_usd": None, "model": "vendor/model", "model_calls": 3}, 0),
    ],
)
def test_an_unknown_price_counts_as_the_most_a_question_may_cost(usage, cost):
    assert cost_of(usage) == cost
