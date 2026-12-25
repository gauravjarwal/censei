"""The live eval's own arithmetic. A wrong budget costs real money."""

import json

import pytest
from evals.live import chart_types, cost_of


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


@pytest.mark.parametrize(
    ("trace", "kind"),
    [
        ({"type": "bar"}, "bar"),
        ({"type": "pie"}, "pie"),
        ({"type": "scatter", "mode": "markers"}, "scatter"),
        ({"type": "scatter", "mode": "markers+text"}, "scatter"),
        ({"type": "scatter", "mode": "lines+markers"}, "line"),
        ({"type": "scatter"}, "line"),
    ],
)
def test_a_line_chart_is_told_apart_from_a_scatter_plot(trace, kind):
    assert chart_types(json.dumps({"data": [trace]})) == {kind}
