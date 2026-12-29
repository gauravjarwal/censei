"""The code half of the claim check: given what a sentence says, is it true?"""

import pytest
from evals.trials.claims_check import Checker, Claim

from censei.ontology.model import load_ontology
from tests.fakes import DATA

RATES = {"jhabua": 29.3, "koraput": 31.3, "nabarangapur": 33.0, "dhar": 43.5}
FACTS = {(p, "literacy_rate", 2011, "females", "rural"): v for p, v in RATES.items()} | {
    ("bhopal", "population_density", 2001, "persons", "total"): 665.0,
    ("bhopal", "population_density", 2011, "persons", "total"): 855.0,
}
WOMEN = {"measure": "literacy rate", "sex": "females", "residence": "rural"}
FOUR = ["Jhabua", "Koraput", "Nabarangapur", "Dhar"]


@pytest.mark.parametrize(
    ("claim", "result"),
    [
        ({"kind": "rank", "place": "Jhabua", "rank": 2, "end": "lowest", "among": FOUR}, "false"),
        ({"kind": "rank", "place": "Jhabua", "rank": 1, "end": "lowest", "among": FOUR}, "true"),
        ({"kind": "rank", "place": "Koraput", "rank": 3, "end": "highest", "among": FOUR}, "true"),
        ({"kind": "rank", "place": "Jhabua", "rank": 1, "end": "lowest"}, "unknown"),
        ({"kind": "value", "place": "Jhabua", "value": 29}, "true"),
        ({"kind": "value", "place": "Jhabua", "value": 31.3}, "false"),
        ({"kind": "value", "place": "Jhabua", "value": 29.3, "year": 2001}, "unknown"),
        ({"kind": "value", "place": "Kerala", "value": 90}, "unknown"),
        ({"kind": "comparison", "place": "Dhar", "other": "Jhabua", "relation": "lower"}, "false"),
    ],
)
def test_a_claim_is_compared_with_the_stored_figures(claim, result):
    checker = Checker(load_ontology(DATA / "ontology.yaml"), FACTS)
    assert checker.check(Claim(**WOMEN, **claim)).result == result


def test_a_rise_called_a_fall_is_false():
    checker = Checker(load_ontology(DATA / "ontology.yaml"), FACTS)
    claim = {"kind": "change", "place": "Bhopal", "measure": "population density"}
    assert checker.check(Claim(**claim, direction="fell")).result == "false"
    assert checker.check(Claim(**claim, direction="rose")).result == "true"
