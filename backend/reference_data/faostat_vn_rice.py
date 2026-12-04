"""FAOSTAT — Viet Nam, rice cultivation: CH4 emissions and harvested area, national, annual.

Round 19: the data file is NOT part of the repository or the API image. FAOSTAT publication
rights for this extract are not verified yet, so the statistics are a local-demo feature: the
API loads them only when `RAG_QA_REFERENCE_STATISTICS_FILE` names the owner-supplied file
(`AgriCarbon_Vietnam_Rice_Demo.csv`, kept outside git) and its bytes match `DATA_SHA256`.
Unset = feature off (production default), not an error.

The file is the owner-supplied filtered extract, kept byte-for-byte: Viet Nam only (M49 704), rice
only, the original units (kt CH4, ha), the original source/flag columns and years 1961–2021.
Two years (2020, 2021) have no harvested area in the source extract: they stay empty here and
the chatbot says so; no value is filled in, interpolated or carried over (Round 17 §3).

This module only parses and validates the file. It refuses a row that is not Viet Nam / rice,
a duplicate year, a year after `MAX_YEAR`, or a malformed number, so a wrong file fails at
start-up instead of producing a wrong answer.
"""

from __future__ import annotations

import csv
import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

#: Path of the owner-supplied extract (outside git). Unset or empty = statistics off.
FILE_ENV = "RAG_QA_REFERENCE_STATISTICS_FILE"
#: sha256 of the file as supplied; a change of the data is a reviewed change of this pin.
DATA_SHA256 = "0a9bc9cbc5c4b4d5acb1e6d5aee993f94e398dc1a32536567a9c6f42ae1ff8ee"
#: No projection or "future" year is ever served (Round 17 §3).
MAX_YEAR = 2021

SOURCE_NAME = "FAOSTAT (FAO)"
DATASET_NAME = "Emissions totals — Rice cultivation, Viet Nam"


class ReferenceDataError(ValueError):
    """The configured reference file is missing, changed or malformed."""


class ReferenceDataNotConfigured(ReferenceDataError):
    """`RAG_QA_REFERENCE_STATISTICS_FILE` is not set: the feature is off (not a fault)."""


def data_file(env: Mapping[str, str] | None = None) -> Path | None:
    value = ((os.environ if env is None else env).get(FILE_ENV) or "").strip()
    return Path(value) if value else None


@dataclass(frozen=True)
class FaostatRiceYear:
    year: int
    ch4_kt: float
    #: None = absent in the source extract (never estimated here).
    harvested_area_ha: float | None
    source: str
    emission_flag: str
    emission_source_file: str
    area_source_file: str | None


def _number(text: str, *, field: str, year: str) -> float | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        raise ReferenceDataError(f"{field} of {year} is not a number: {text!r}") from None
    if value < 0 or value != value or value in (float("inf"), float("-inf")):
        raise ReferenceDataError(f"{field} of {year} is not a finite non-negative number")
    return value


def parse_rows(raw: bytes) -> tuple[FaostatRiceYear, ...]:
    text = raw.decode("utf-8-sig")
    rows: list[FaostatRiceYear] = []
    seen: set[int] = set()
    for row in csv.DictReader(text.splitlines()):
        year_text = (row.get("year") or "").strip()
        if row.get("area_m49") != "704" or row.get("area") != "Viet Nam" or row.get("crop") != "Rice":
            raise ReferenceDataError(f"row {year_text!r} is not Viet Nam rice")
        try:
            year = int(year_text)
        except ValueError:
            raise ReferenceDataError(f"year is not an integer: {year_text!r}") from None
        if year in seen:
            raise ReferenceDataError(f"duplicate year {year}")
        if year > MAX_YEAR:
            raise ReferenceDataError(f"year {year} is after {MAX_YEAR}: no projected data is served")
        seen.add(year)
        ch4 = _number(row.get("ch4_kt", ""), field="ch4_kt", year=year_text)
        if ch4 is None:
            raise ReferenceDataError(f"ch4_kt of {year} is missing")
        rows.append(FaostatRiceYear(
            year=year, ch4_kt=ch4,
            harvested_area_ha=_number(row.get("harvested_area_ha", ""), field="harvested_area_ha", year=year_text),
            source=(row.get("source") or "").strip(), emission_flag=(row.get("emission_flag") or "").strip(),
            emission_source_file=(row.get("emission_source_file") or "").strip(),
            area_source_file=(row.get("area_source_file") or "").strip() or None,
        ))
    if not rows:
        raise ReferenceDataError("no rows")
    return tuple(sorted(rows, key=lambda r: r.year))


@lru_cache(maxsize=1)
def _load(path: Path) -> tuple[FaostatRiceYear, ...]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ReferenceDataError(f"cannot read the reference file: {type(exc).__name__}") from exc
    digest = hashlib.sha256(raw).hexdigest()
    if digest != DATA_SHA256:
        raise ReferenceDataError(f"reference file sha256 {digest} is not the pinned {DATA_SHA256}")
    return parse_rows(raw)


def load_faostat_vn_rice() -> tuple[FaostatRiceYear, ...]:
    """The validated rows, sorted by year. Raises `ReferenceDataNotConfigured` when no file is
    configured, `ReferenceDataError` when the file is missing or is not the pinned file."""
    path = data_file()
    if path is None:
        raise ReferenceDataNotConfigured(f"{FILE_ENV} is not set")
    return _load(path)


load_faostat_vn_rice.cache_clear = _load.cache_clear  # type: ignore[attr-defined]
