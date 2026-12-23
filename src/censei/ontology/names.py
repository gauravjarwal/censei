"""Matches the words people use to the measures and places in the reports."""

import re
from dataclasses import dataclass
from difflib import get_close_matches

from censei.contracts import PlaceKind
from censei.ontology.model import MeasureDef, Ontology, PlaceDef


def plain(name: str) -> str:
    return re.sub(r"[\W_]+", " ", name).lower().strip()


@dataclass(frozen=True)
class Unknown:
    """A name we couldn't match, with the closest ones we know."""

    name: str
    similar: list[str]

    def __str__(self) -> str:
        hint = f" Did you mean: {', '.join(self.similar)}?" if self.similar else ""
        return f"'{self.name}' isn't in the reports.{hint}"


class Names[T: MeasureDef | PlaceDef]:
    """Exact matches only. A near match is suggested, never assumed: Bangalore isn't Bangalore
    Rural."""

    def __init__(self, items: list[T]) -> None:
        self._items: dict[str, T] = {}
        for item in items:
            for name in (item.id, item.name, *item.aliases):
                self._items[plain(name)] = item

    def find(self, name: str) -> T | Unknown:
        wanted = plain(name)
        for form in (
            wanted,
            re.sub(r"^(the )?(state|district) of | (district|state)$", "", wanted),
        ):
            if form in self._items:
                return self._items[form]
        containing = [k for k in self._items if wanted and (wanted in k or k in wanted)]
        close = get_close_matches(wanted, self._items, n=5, cutoff=0.6)
        similar = dict.fromkeys(self._items[k].name for k in [*close, *containing])
        return Unknown(name, list(similar)[:5])


def measure_names(ontology: Ontology) -> Names[MeasureDef]:
    return Names(ontology.measures)


def place_names(ontology: Ontology) -> Names[PlaceDef]:
    return Names(ontology.places)


def state_names(ontology: Ontology) -> Names[PlaceDef]:
    return Names([p for p in ontology.places if p.kind == PlaceKind.STATE])
