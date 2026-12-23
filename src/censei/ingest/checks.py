"""Arithmetic checks on loaded values.

A failed check never changes a value. It marks it, so the agent can warn about it.
"""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal

from censei.contracts import CheckStatus, RelationKind, Residence, Sex
from censei.ingest.statements import Column
from censei.ontology.model import Ontology

RATIOS = {"sex_ratio": "population", "child_sex_ratio": "child_population"} | {
    f"{group}_sex_ratio": f"{group}_population" for group in ("sc", "st")
}


@dataclass
class Value:
    """A number together with where it was printed."""

    place: str
    column: Column
    number: Decimal
    table: int
    row_index: int
    column_index: int
    problems: list[str] = field(default_factory=list)
    checked: bool = False

    @property
    def status(self) -> CheckStatus:
        if self.problems:
            return CheckStatus.FAILED
        return CheckStatus.PASSED if self.checked else CheckStatus.NOT_CHECKED


Key = tuple[str, Column]
Groups = dict[Key, list[Value]]


@dataclass(frozen=True)
class Equation:
    """`result` should equal the numbers in `inputs`, combined."""

    name: str
    result: Key
    inputs: tuple[Key, ...]
    expected: Decimal
    tolerance: Decimal = Decimal(0)


def column(measure: str, like: Column, **changes: object) -> Column:
    values = {"year": like.year, "residence": like.residence, "sex": like.sex} | changes
    return Column(measure, **values)  # type: ignore[arg-type]


def rounding(value: Decimal) -> Decimal:
    """How far a printed figure can be from the exact one: half its last digit."""
    exponent = value.as_tuple().exponent
    return Decimal(5).scaleb(int(exponent) - 1)


def equations(numbers: dict[Key, Decimal], ontology: Ontology) -> Iterator[Equation]:
    parts: dict[str, list[tuple[str, ...]]] = defaultdict(list)
    for group in worker_groups(ontology):
        parts[group[0]].append(group[1:])
    districts = defaultdict(list)
    for district in ontology.places:
        if district.state:
            districts[district.state].append(district.id)

    def total(name: str, result: Key, inputs: list[Key]) -> Iterator[Equation]:
        if all(key in numbers for key in inputs):
            yield Equation(
                name, result, tuple(inputs), sum((numbers[k] for k in inputs), Decimal(0))
            )

    def ratio(  # noqa: PLR0917
        name: str, result: Key, top: Key, bottom: Key, scale: int, minus: Key | None = None
    ) -> Iterator[Equation]:
        inputs = tuple(k for k in (top, bottom, minus) if k)
        if all(key in numbers for key in inputs):
            base = numbers[bottom] - (numbers[minus] if minus else 0)
            if base:
                expected = numbers[top] * scale / base
                yield Equation(name, result, inputs, expected, rounding(numbers[result]))

    for (place, col), _ in numbers.items():
        measure = ontology.measure_by_id[col.measure]
        key = (place, col)
        if measure.can_be_summed and measure.unit == "people":
            if col.residence == Residence.TOTAL:
                sides = (Residence.RURAL, Residence.URBAN)
                yield from total(
                    "rural + urban",
                    key,
                    [(place, column(col.measure, col, residence=r)) for r in sides],
                )
            if col.sex == Sex.PERSONS:
                sexes = (Sex.MALES, Sex.FEMALES)
                yield from total(
                    "males + females",
                    key,
                    [(place, column(col.measure, col, sex=s)) for s in sexes],
                )
            for group in parts[col.measure]:
                yield from total("sum of parts", key, [(place, column(m, col)) for m in group])
            if place in districts:
                yield from total("sum of districts", key, [(d, col) for d in districts[place]])
        if measure.formula:
            top, bottom = measure.formula.numerator, measure.formula.denominator
            yield from ratio(
                "share", key, (place, column(top, col)), (place, column(bottom, col)),
                measure.formula.scale,
            )  # fmt: skip
        if base := RATIOS.get(col.measure):
            women, men = (column(base, col, sex=s) for s in (Sex.FEMALES, Sex.MALES))
            yield from ratio("females per 1000 males", key, (place, women), (place, men), 1000)
        if col.measure == "literacy_rate":
            top_col, all_col, children = (
                column(m, col) for m in ("literates", "population", "child_population")
            )
            yield from ratio(
                "literates aged 7+", key, (place, top_col), (place, all_col), 100, (place, children)
            )


def worker_groups(ontology: Ontology) -> list[tuple[str, ...]]:
    """Complete sets of parts, such as (total_workers, main_workers, marginal_workers).

    A total can be split in more than one way. Parts quoted from the same sentence belong together.
    """
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for relation in ontology.relations:
        if relation.kind == RelationKind.PART_OF:
            groups[relation.object, relation.quote].append(relation.subject)
    return [(whole, *members) for (whole, _), members in groups.items()]


def check(values: list[Value], ontology: Ontology) -> list[str]:
    """Mark every value as passed, failed or not checked. Returns the problems found."""
    groups: Groups = defaultdict(list)
    for value in values:
        groups[value.place, value.column].append(value)

    problems = []
    for (place, col), same in groups.items():
        if len({v.number for v in same}) > 1:
            printed = ", ".join(str(v.number) for v in same)
            problems.append(f"{place}, {col.label}: tables disagree ({printed})")
            for value in same:
                value.problems.append(problems[-1])

    numbers = {key: same[0].number for key, same in groups.items()}
    for equation in equations(numbers, ontology):
        involved = [v for key in (equation.result, *equation.inputs) for v in groups[key]]
        found = numbers[equation.result]
        if abs(found - equation.expected) > equation.tolerance:
            place, col = equation.result
            problems.append(
                f"{place}, {col.label}: printed {found}, but {equation.name} gives "
                f"{equation.expected.quantize(Decimal('0.01'))}"
            )
            # Only the result is marked: which of the inputs is wrong can't be known.
            for value in groups[equation.result]:
                value.problems.append(problems[-1])
        for value in involved:
            value.checked = True
    return problems
