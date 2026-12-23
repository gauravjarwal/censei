"""Reads and validates data/ontology.yaml."""

from functools import cached_property
from pathlib import Path
from typing import Self

import yaml
from pydantic import BaseModel, ConfigDict, model_validator

from censei.contracts import PlaceKind, RelationKind


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Formula(Strict):
    numerator: str
    denominator: str
    scale: int


class MeasureDef(Strict):
    id: str
    name: str
    aliases: list[str]
    definition: str
    unit: str
    can_be_summed: bool
    formula: Formula | None = None


class PlaceDef(Strict):
    id: str
    name: str
    kind: PlaceKind
    census_code: str
    aliases: list[str]
    state: str | None = None


class RelationDef(Strict):
    kind: RelationKind
    subject: str
    object: str
    document: str
    quote: str


class Ontology(BaseModel):
    model_config = ConfigDict(extra="forbid", ignored_types=(cached_property,))

    measures: list[MeasureDef]
    places: list[PlaceDef]
    relations: list[RelationDef]

    @cached_property
    def measure_by_id(self) -> dict[str, MeasureDef]:
        return {m.id: m for m in self.measures}

    @cached_property
    def place_by_code(self) -> dict[str, PlaceDef]:
        return {p.census_code: p for p in self.places}

    @model_validator(mode="after")
    def every_reference_exists(self) -> Self:
        measures, places = {m.id for m in self.measures}, {p.id for p in self.places}
        for measure in self.measures:
            if measure.formula:
                needed = {measure.formula.numerator, measure.formula.denominator}
                if not needed <= measures:
                    raise ValueError(f"{measure.id}: unknown measure in its formula")
        for place in self.places:
            if (place.kind == PlaceKind.DISTRICT) != (place.state in places):
                raise ValueError(f"{place.id}: a district needs a known state, a state has none")
        for relation in self.relations:
            known = {relation.subject}
            if relation.kind != RelationKind.DESCRIBED_AS:
                known.add(relation.object)
            if not known <= measures | places:
                raise ValueError(f"{relation.subject} {relation.kind}: unknown id")
        return self


def load_ontology(path: Path) -> Ontology:
    return Ontology.model_validate(yaml.safe_load(path.read_text()))
