"""Understands the district statement tables from their titles.

Every report uses the same titles and the same column order, but numbers the statements
differently. So a table is recognised by its title, and each value column gets its meaning here.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from censei.contracts import Residence, Sex

ALL_RESIDENCES = (Residence.TOTAL, Residence.RURAL, Residence.URBAN)


@dataclass(frozen=True)
class Column:
    measure: str
    year: int
    residence: Residence = Residence.TOTAL
    sex: Sex = Sex.PERSONS

    @property
    def label(self) -> str:
        sex = "" if self.sex == Sex.PERSONS else f", {self.sex}"
        return f"{self.measure} {self.year}, {self.residence}{sex}"


Layout = Callable[[Sex], list[Column]]


def spread(measure: str, year: int, sex: Sex = Sex.PERSONS) -> list[Column]:
    return [Column(measure, year, residence, sex) for residence in ALL_RESIDENCES]


def count_and_rate(count: str, rate: str) -> Layout:
    return lambda sex: [
        *spread(count, 2011, sex),
        *spread(rate, 2001, sex),
        *spread(rate, 2011, sex),
    ]


def both_2011(first: str, second: str) -> Layout:
    return lambda sex: [*spread(first, 2011, sex), *spread(second, 2011, sex)]


def two_censuses(measure: str) -> Layout:
    return lambda _: [*spread(measure, 2001), *spread(measure, 2011)]


def males_and_females(measure: str) -> Layout:
    return lambda _: [*spread(measure, 2011, Sex.MALES), *spread(measure, 2011, Sex.FEMALES)]


def share_of_state(_: Sex) -> list[Column]:
    by_sex = [Column("population", 2011, sex=s) for s in (Sex.PERSONS, Sex.MALES, Sex.FEMALES)]
    return [*by_sex, Column("population_share", 2011)]


def rural_and_urban_share(_: Sex) -> list[Column]:
    sides = (Residence.RURAL, Residence.URBAN)
    return [Column("residence_share", year, side) for year in (2001, 2011) for side in sides]


def density(_: Sex) -> list[Column]:
    return [Column("population_density", 2001), Column("population_density", 2011)]


# Order matters: the first match wins, so specific titles come before general ones.
LAYOUTS: list[tuple[str, Layout]] = [
    (r"sex ratio.*among scheduled castes", two_censuses("sc_sex_ratio")),
    (r"sex ratio.*among scheduled tribes", two_censuses("st_sex_ratio")),
    (r"percentage of scheduled castes to total", two_censuses("sc_share")),
    (r"percentage of scheduled tribes to total", two_censuses("st_share")),
    (r"scheduled caste population by sex", males_and_females("sc_population")),
    (r"scheduled tribe population by sex", males_and_females("st_population")),
    (r"scheduled caste population and decadal", both_2011("sc_population", "sc_decadal_change")),
    (r"scheduled tribe population and decadal", both_2011("st_population", "st_decadal_change")),
    (r"child population", count_and_rate("child_population", "child_population_share")),
    (r"child sex ratio", two_censuses("child_sex_ratio")),
    (r"^sex ratio", two_censuses("sex_ratio")),
    (r"^population and decadal", both_2011("population", "population_decadal_change")),
    (r"^population and percentage share", share_of_state),
    (r"^proportion of rural and urban", rural_and_urban_share),
    (r"^density of population", density),
    (r"^literates and literacy", count_and_rate("literates", "literacy_rate")),
    (r"^total workers", count_and_rate("total_workers", "work_participation_rate")),
    (r"^marginal workers 3 6", both_2011("marginal_3_6_months", "marginal_3_6_months_share")),
    (
        r"^marginal workers less than 3",
        both_2011("marginal_under_3_months", "marginal_under_3_months_share"),
    ),
    *(
        (f"^{measure.replace('_', ' ')}", count_and_rate(measure, f"{measure}_share"))
        for measure in (
            "main_workers",
            "marginal_workers",
            "cultivators",
            "agricultural_labourers",
            "household_industry_workers",
            "other_workers",
        )
    ),
]

STATEMENT_NUMBER = re.compile(r"^\W*statement\W*(\d+)\b\W*", re.IGNORECASE)


def statement_number(title: str) -> str | None:
    found = STATEMENT_NUMBER.match(title)
    return found[1] if found else None


def plain_title(title: str) -> str:
    return re.sub(r"\W+", " ", STATEMENT_NUMBER.sub("", title)).lower().strip()


def columns_for(title: str) -> list[Column] | None:
    """What each value column means, or None if this isn't a district statement."""
    plain = plain_title(title)
    sexes = re.findall(r"\b(persons|males|females)\b", plain)
    # "females per 1000 males" describes a ratio, not who the table is about.
    sex = Sex(sexes[-1]) if sexes and "ratio" not in plain else Sex.PERSONS
    for pattern, layout in LAYOUTS:
        if re.search(pattern, plain):
            return layout(sex)
    return None


def parse_number(text: str) -> Decimal | None:
    """Reads both comma styles: 6,10,95,297 and 72,626,809. Blank and '-' mean no value."""
    compact = text.replace(",", "").replace(" ", "")
    if compact in {"", "-", "--", "NA", "N.A."}:
        return None
    try:
        value = Decimal(compact)
    except InvalidOperation:
        raise ValueError(f"not a number: {text!r}") from None
    if not value.is_finite():
        raise ValueError(f"not a number: {text!r}")
    return value
