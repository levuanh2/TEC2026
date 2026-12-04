"""Published national reference statistics as system facts (Round 17: FAOSTAT, Viet Nam rice).

Pure: the rows are parsed and validated outside the RAG core (`reference_data/`) and handed in
by the composition root. Values are copied as published; the one derived value, CH4 per
harvested hectare, is a single division of two published values of the SAME year, rounded to
one decimal, and carries that derivation in its provenance. A year without a published
harvested area has no per-hectare value (None = "not available", never estimated).

The facts are public (no organization, no season), so `assert_fact_scope` accepts them like a
public benchmark, and they are INFORMATIONAL_SAFE: a READ answer may state them, always labelled
as national statistics, never as data of the caller's season.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from .models import FactKind, GroundedFact, Scalar
from .question_scope import question_topics

PREFIX = "reference.faostat_vn_rice"
SOURCE = "faostat"
#: At most this many explicitly asked years are stated in one answer.
MAX_YEARS_PER_ANSWER = 3
#: FAO Statistical Database Terms of Use (https://www.fao.org/contact-us/terms/db-terms-of-use/en/):
#: CC BY 4.0 unless the dataset metadata says otherwise; attribution required; derived values are
#: labelled as AgriCarbon's own calculation, never as FAO output.
LICENCE = "CC BY 4.0"
ATTRIBUTION = ("FAO. FAOSTAT: Emissions totals — Rice cultivation, Viet Nam. Accessed on 14 November 2023. "
               "https://www.fao.org/faostat/en/#data. Licence: CC-BY-4.0.")
_YEAR = re.compile(r"(?<!\d)(1[89]\d\d|2\d\d\d)(?!\d)")


@dataclass(frozen=True)
class NationalRiceStatistic:
    year: int
    ch4_kt: float
    harvested_area_ha: float | None
    source: str
    emission_flag: str
    emission_source_file: str
    area_source_file: str | None


def asked_years(question: str) -> tuple[int, ...]:
    """Four-digit years written in the question, in order, without repeats."""
    seen: list[int] = []
    for match in _YEAR.finditer(question or ""):
        year = int(match.group(1))
        if year not in seen:
            seen.append(year)
    return tuple(seen)


def year_fact_id(year: int, name: str) -> str:
    return f"{PREFIX}.{year}.{name}"


FIRST_YEAR_ID = f"{PREFIX}.range.first_year"
LAST_YEAR_ID = f"{PREFIX}.range.last_year"


class NationalReferenceStatistics:
    """`facts_for(question)`: the national facts a READ answer about that question may use."""

    def __init__(self, rows: Sequence[NationalRiceStatistic]) -> None:
        if not rows:
            raise ValueError("no reference rows")
        self._rows = {row.year: row for row in rows}
        if len(self._rows) != len(rows):
            raise ValueError("duplicate reference year")
        self.first_year, self.last_year = min(self._rows), max(self._rows)

    def years_for(self, question: str) -> tuple[int, ...]:
        """Asked years that exist in the data (at most `MAX_YEARS_PER_ANSWER`); the latest year
        when the question names none."""
        asked = asked_years(question)
        if not asked:
            return (self.last_year,)
        return tuple(year for year in asked if year in self._rows)[:MAX_YEARS_PER_ANSWER]

    def facts_for(self, question: str) -> tuple[GroundedFact, ...]:
        topics, out_of_scope, _generic = question_topics(question)
        if out_of_scope or "national" not in topics:
            return ()
        facts = [
            self._fact(FIRST_YEAR_ID, str(self.first_year), None, {}),
            self._fact(LAST_YEAR_ID, str(self.last_year), None, {}),
        ]
        for year in self.years_for(question):
            row = self._rows[year]
            provenance: dict[str, Scalar] = {
                "dataset": "FAOSTAT Emissions totals, rice cultivation, Viet Nam (M49 704)",
                "year": year, "method": row.source, "emission_flag": row.emission_flag,
                "emission_source_file": row.emission_source_file,
            }
            area_provenance = {**provenance, "area_source_file": row.area_source_file}
            facts.append(self._fact(year_fact_id(year, "year"), str(year), None, provenance))
            facts.append(self._fact(year_fact_id(year, "ch4_kt"), row.ch4_kt, "kt CH4", provenance))
            facts.append(self._fact(year_fact_id(year, "harvested_area_ha"), row.harvested_area_ha, "ha",
                                    area_provenance))
            per_ha = (None if not row.harvested_area_ha
                      else round(row.ch4_kt * 1_000_000 / row.harvested_area_ha, 1))
            facts.append(self._fact(
                year_fact_id(year, "ch4_kg_per_ha"), per_ha, "kg CH4/ha",
                {**area_provenance, "derivation": "AgriCarbon: ch4_kt x 1e6 / harvested_area_ha, rounded to 0.1"},
            ))
        return tuple(facts)

    @staticmethod
    def _fact(fact_id: str, value: Scalar, unit: str | None, provenance: dict[str, Scalar]) -> GroundedFact:
        return GroundedFact(fact_id=fact_id, kind=FactKind.REFERENCE_STATISTIC, value=value, unit=unit,
                            source=SOURCE, provenance={"source": "FAOSTAT (FAO)", "licence": LICENCE,
                                                       "attribution": ATTRIBUTION, **provenance})
