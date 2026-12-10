"""Structured extraction from redacted housing posts (spec 4.2).

`DeterministicExtractor` is the default (tests and demo). Post text is data, never
instructions: the parser only pattern-matches it, and every result is validated against
`Extraction` before use. Unknown values stay null; nothing is guessed.
"""

from __future__ import annotations

import re
from datetime import date
from fractions import Fraction
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.housing.normalize import PROPERTY_SUFFIXES, is_generic
from app.services.money import round_half_up

EXTRACTOR_VERSION = "deterministic-1"
MAX_RENT_CENTS = 1_000_000  # $10,000 a month: anything higher is not a student rent


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    text: str = Field(max_length=200)


class Extraction(BaseModel):
    """The extraction JSON schema. Any output that doesn't validate is discarded."""

    model_config = ConfigDict(extra="forbid")

    property_name: str | None = Field(default=None, max_length=200)
    address: str | None = Field(default=None, max_length=300)
    monthly_rent_cents: int | None = Field(default=None, ge=0, le=MAX_RENT_CENTS)
    monthly_rent_high_cents: int | None = Field(default=None, ge=0, le=MAX_RENT_CENTS)
    rent_basis: Literal["per_person", "whole_unit", "unknown"] = "unknown"
    rent_converted_from_weekly: bool = False
    room_type: Literal["private_bedroom", "shared_bedroom", "other", "unknown"] = "unknown"
    bedrooms: int | None = Field(default=None, ge=0, le=10)
    bathrooms: float | None = Field(default=None, ge=0, le=10)
    occupants: int | None = Field(default=None, ge=1, le=12)
    utilities_included: Literal["yes", "no", "unknown"] = "unknown"
    utilities_estimate_cents: int | None = Field(default=None, ge=0, le=200_000)
    available_from: date | None = None
    available_until: date | None = None
    listing_type: Literal["offer", "wanted", "discussion"] = "discussion"
    mention_type: Literal["recommendation", "complaint", "advertisement", "neutral"] = "neutral"
    evidence_spans: list[Evidence] = Field(default_factory=list, max_length=40)
    confidence: float = Field(default=0.0, ge=0, le=1)
    warnings: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _ranges(self) -> Extraction:
        if (
            self.monthly_rent_high_cents is not None
            and self.monthly_rent_cents is not None
            and self.monthly_rent_high_cents < self.monthly_rent_cents
        ):
            raise ValueError("rent range is reversed")
        if (
            self.available_from
            and self.available_until
            and self.available_until < self.available_from
        ):
            raise ValueError("availability ends before it starts")
        return self


class Extractor(Protocol):
    version: str

    def extract(self, redacted_text: str, *, published: date | None = None) -> Extraction: ...


# ------------------------------------------------------------------ patterns

_MONEY = r"\$\s?(?P<{n}>\d{{1,2}},\d{{3}}|\d{{2,5}})(?:\.(?P<{n}c>\d{{2}}))?"
_M1 = _MONEY.format(n="a")
_M2 = _MONEY.format(n="b").replace(r"\$\s?", r"\$?\s?")
RENT_RANGE = re.compile(rf"{_M1}\s*(?:-|–|to)\s*{_M2}", re.IGNORECASE)
RENT_ONE = re.compile(_M1)
WEEKLY_AFTER = re.compile(r"^\s*(?:/|per|a|an|each)?\s*(?:wk|week|weekly)\b", re.IGNORECASE)
MONTHLY_AFTER = re.compile(r"^\s*(?:/|per|a|an|each)?\s*(?:mo|month|monthly|mth)\b", re.IGNORECASE)
PER_PERSON = re.compile(
    r"\b(?:per|a|/)\s*(?:person|head|room|bed|tenant|roommate)\b|\beach\b|\bper\s*pp\b|/pp\b|"
    r"\bpp\b|\bper\s+person\b|\bindividual(?:ly)?\b|\bmy (?:share|portion|part)\b|\bfor my room\b",
    re.IGNORECASE,
)
WHOLE_UNIT = re.compile(
    r"\b(?:total|whole (?:unit|apartment|apt|place|house)|entire (?:unit|apartment|apt|place|"
    r"house)|for the (?:apartment|apt|unit|house|place)|split (?:between|among|by|evenly)|"
    r"full (?:apartment|unit|rent))\b",
    re.IGNORECASE,
)
DEPOSIT_CONTEXT = re.compile(
    r"(?:deposit|fee|fees|application|admin|pet|parking|utilit(?:y|ies)|bills?|internet|wifi|"
    r"electric(?:ity)?|water|gas)\W{0,3}(?:\w+\W+){0,2}$",
    re.IGNORECASE,
)
UTIL_AFTER = re.compile(
    r"^\s*(?:/\s*mo\s*|per month\s*|a month\s*)?(?:for |in |of )?(?:utilit|bills|electric)",
    re.IGNORECASE,
)
FEE_AFTER = re.compile(r"^\s*(?:deposit|security deposit|application fee|fee|admin fee)", re.I)
UTIL_WORD = r"ut[il]{1,3}t[il]{0,2}es"


def _u(pattern: str) -> str:
    return pattern.replace("{U}", UTIL_WORD)


UTIL_YES = re.compile(
    _u(
        r"\b(?:{U}|bills|util)\s*(?:are\s*)?(?:all\s*)?(?:included|incl\.?|covered|paid)\b|"
        r"\b(?:all\s*)?(?:{U}|bills)\s*inc\b|\bincludes?\s*(?:all\s*)?(?:{U}|bills)\b|"
        r"\binc(?:l\.?|luding)?\s*(?:all\s*)?(?:{U}|bills)\b|\ball bills paid\b|\babp\b"
    ),
    re.IGNORECASE,
)
UTIL_NO = re.compile(
    _u(
        r"\b(?:{U}|bills|util)\s*(?:are\s*)?(?:not included|extra|separate|excluded|"
        r"split|not covered|additional|on top)\b|\b(?:{U}|bills)\b[^.\n]{0,30}?\b(?:extra|"
        r"not included|separate)\b|\bplus (?:{U}|bills)\b|\+\s*(?:{U}|"
        r"bills|util)\b|\b(?:excluding|excl\.?|without|w/o) (?:{U}|bills)\b|\bnot including"
        r" (?:{U}|bills)\b"
    ),
    re.IGNORECASE,
)
UTIL_EST = re.compile(
    _u(
        r"(?:{U}|bills|util)[^.$\n]{0,25}?(?:about|around|approx\.?|~|roughly)?\s*\$\s?"
        r"(?P<a>\d{2,4})|\$\s?(?P<b>\d{2,4})\s*(?:/\s*mo\s*|per month\s*|a month\s*)?(?:for |in )?"
        r"(?:{U}|bills)"
    ),
    re.IGNORECASE,
)
BED_BATH = re.compile(
    r"\b(?P<bd>\d)\s*(?:b|br|bd|bed|beds|bedroom|bedrooms)\s*(?:/|,|\s|and|&|-|x)?\s*"
    r"(?P<ba>\d(?:\.5)?)\s*(?:b|ba|bath|baths|bathroom|bathrooms)\b|\b(?P<bd2>\d)x(?P<ba2>\d(?:\.5)?)\b",
    re.IGNORECASE,
)
BEDS_ONLY = re.compile(r"\b(?P<bd>\d)\s*(?:br|bd|bed|beds|bedroom|bedrooms)\b", re.IGNORECASE)
OCCUPANTS = re.compile(
    r"\b(?P<n>\d|one|two|three|four|five|six)\s*(?:people|persons|occupants|tenants|residents|"
    r"girls|guys|students)\s*(?:total|in total|living|in the (?:unit|apartment|apt))?\b",
    re.IGNORECASE,
)
STUDIO = re.compile(
    r"\bstudio\b|\bwhole (?:apartment|apt|unit|place|house)\b|\b1\s*b(?:r|d)?\s*/?\s*1\s*ba?\b",
    re.I,
)
PRIVATE = re.compile(
    r"\b(?:private|own|single|individual|master|separate)\s*(?:bed)?room\b|"
    r"\bprivate bed(?:room)?\b|\bown bed(?:room)?\b|\broom to (?:myself|yourself)\b",
    re.IGNORECASE,
)
SHARED = re.compile(
    r"\bshared?\s*(?:bed)?room\b|\bshare (?:a|the|my) (?:bed)?room\b|\broommate in (?:the )?same"
    r" room\b|\bshared bedroom\b|\bbunk\b|\bdouble occupancy\b",
    re.IGNORECASE,
)
WANTED = re.compile(
    r"\b(?:looking for|iso|in search of|searching for|need(?:ing)? (?:a|an) (?:room|place|"
    r"apartment|sublease|roommate)|want(?:ing)? to (?:rent|find|lease)|anyone (?:have|know|"
    r"has|subleasing|selling))\b",
    re.IGNORECASE,
)
OFFER = re.compile(
    r"\b(?:av[ai]{1,2}l[ai]?b(?:le|el)|whole (?:\w+ )?(?:house|unit|apartment|apt|place)\b|"
    r"(?:house|studio|apartments?|apt|unit|townhomes?|townhouse|lofts|flats|village|commons)"
    r" for \$|for rent|sublease|subleasing|sublet|subletting|lease takeover|take over my"
    r" lease|taking over|room for rent|spot open|opening|vacancy|move[- ]in ready|now leasing"
    r"|leasing now|renting out|room open|spot available|for (?:spring|summer|fall|winter)\b"
    r"|room (?:at|in) )\b",
    re.IGNORECASE,
)
RECOMMEND = re.compile(
    r"\b(?:recommend(?:ed)?|loved?|great (?:place|management|maintenance|location)|would (?:live|"
    r"rent|stay) (?:there )?again|best (?:place|apartment|complex)|highly recommend|"
    r"responsive (?:management|maintenance)|10/10|five stars?|5 stars?)\b",
    re.IGNORECASE,
)
NOT_RECOMMEND = re.compile(
    r"\b(?:(?:do not|don't|dont|wouldn't|would not|never|not) (?:recommend|rent|live|go)|avoid|"
    r"terrible|horrible|awful|worst|roach(?:es)?|bed ?bugs|mold|scam|never again|stay away|"
    r"rude (?:staff|management)|broken|unresponsive|1 star|one star)\b",
    re.IGNORECASE,
)
_SUFFIX_RE = "|".join(sorted((re.escape(s) for s in PROPERTY_SUFFIXES), key=len, reverse=True))
PROPERTY_NAME = re.compile(
    rf"(?P<name>(?:[A-Z][A-Za-z0-9'&.-]*\s+){{1,4}}(?i:{_SUFFIX_RE})\b)",
)
# Capitalized words that start sentences or describe the offer, not part of a property name.
LEAD_STOP = {
    "room",
    "rooms",
    "available",
    "avoid",
    "shared",
    "private",
    "sublease",
    "subleasing",
    "sublet",
    "lease",
    "takeover",
    "looking",
    "need",
    "i",
    "my",
    "we",
    "our",
    "at",
    "in",
    "near",
    "anyone",
    "has",
    "have",
    "is",
    "does",
    "the",
    "a",
    "an",
    "for",
    "rent",
    "spot",
    "open",
    "loved",
    "love",
    "living",
    "lived",
    "live",
    "moving",
    "stay",
    "staying",
    "hi",
    "hey",
    "hello",
    "update",
    "psa",
    "warning",
    "review",
    "recommend",
    "recommendation",
    "new",
    "cheap",
    "affordable",
    "big",
    "huge",
    "nice",
    "great",
    "beautiful",
    "furnished",
    "female",
    "male",
    "girls",
    "guys",
    "only",
    "urgent",
    "asap",
    "spring",
    "summer",
    "fall",
    "winter",
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
    "studio",
    "bedroom",
    "master",
    "single",
    "double",
    "utd",
    "near utd",
    "comet",
    "comets",
    "dm",
    "text",
    "call",
    "contact",
    "if",
    "it",
    "this",
    "that",
    "just",
    "also",
    "be",
    "will",
    "who",
    "what",
    "which",
    "where",
    "how",
    "anybody",
    "and",
    "or",
    "but",
    "so",
    "to",
    "from",
    "with",
    "of",
    "on",
    "by",
    "per",
    "each",
}
ADDRESS = re.compile(
    r"\b\d{2,6}\s+(?:[NSEW]\.?\s+)?(?:[A-Z][a-z]+\s+){1,3}(?:St|Street|Rd|Road|Dr|Drive|Ave|"
    r"Avenue|Blvd|Boulevard|Pkwy|Parkway|Ln|Lane|Way|Ct|Court|Cir|Circle|Pl|Place|Trl|Trail|"
    r"Hwy|Highway)\b\.?"
)
_MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))
DATE_WORDS = re.compile(
    rf"\b(?P<mon>{_MONTH_RE})\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<year>20\d\d))?\b",
    re.IGNORECASE,
)
DATE_NUM = re.compile(r"\b(?P<m>\d{1,2})/(?P<d>\d{1,2})(?:/(?P<y>20\d\d|\d\d))?\b")
FROM_CUE = re.compile(
    r"(?:available|avail\.?|move[- ]in|starting|start(?:s)?|from|beginning|begins?|as of|"
    r"lease starts?)\W{0,3}(?:on\s+)?$",
    re.IGNORECASE,
)
UNTIL_CUE = re.compile(
    r"(?:until|till|thru|through|to|ends?|ending|lease ends?|end of lease|expires?)\W{0,3}"
    r"(?:on\s+)?$",
    re.IGNORECASE,
)
_WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def _cents(whole: str, frac: str | None) -> int:
    return int(whole.replace(",", "")) * 100 + int(frac or 0)


class DeterministicExtractor:
    version = EXTRACTOR_VERSION

    def extract(self, redacted_text: str, *, published: date | None = None) -> Extraction:
        text = redacted_text[:5000]
        ev: list[Evidence] = []
        warnings: list[str] = []

        def note(fieldname: str, m: re.Match[str], group: int | str = 0) -> None:
            if len(ev) < 40:
                ev.append(
                    Evidence(
                        field=fieldname,
                        start=m.start(group),
                        end=m.end(group),
                        text=m.group(group)[:200],
                    )
                )

        out: dict[str, object] = {}

        # Listing and mention type.
        wanted, offer = WANTED.search(text), OFFER.search(text)
        rec, comp = RECOMMEND.search(text), NOT_RECOMMEND.search(text)
        if wanted and not (offer and offer.start() < wanted.start()):
            out["listing_type"] = "wanted"
            note("listing_type", wanted)
        elif offer:
            out["listing_type"] = "offer"
            note("listing_type", offer)
        if comp:
            out["mention_type"] = "complaint"
            note("mention_type", comp)
        elif rec:
            out["mention_type"] = "recommendation"
            note("mention_type", rec)
        elif out.get("listing_type") == "offer":
            out["mention_type"] = "advertisement"

        # Rent. Skip amounts that are deposits, fees or utilities.
        rents: list[tuple[int, int | None, bool, re.Match[str]]] = []
        hi: int | None
        for m in RENT_RANGE.finditer(text):
            if DEPOSIT_CONTEXT.search(text[max(0, m.start() - 30) : m.start()]):
                continue
            lo, hi = _cents(m["a"], m["ac"]), _cents(m["b"], m["bc"])
            if hi >= lo:
                rents.append((lo, hi, bool(WEEKLY_AFTER.match(text[m.end() :])), m))
        covered = [(m.start(), m.end()) for *_r, m in rents]
        for m in RENT_ONE.finditer(text):
            if any(s <= m.start() < e for s, e in covered):
                continue
            before = text[max(0, m.start() - 30) : m.start()]
            after = text[m.end() : m.end() + 40]
            if DEPOSIT_CONTEXT.search(before) or UTIL_AFTER.match(after) or FEE_AFTER.match(after):
                continue
            rents.append((_cents(m["a"], m["ac"]), None, bool(WEEKLY_AFTER.match(after)), m))
        if rents:
            lo, hi_or_none, weekly, m = rents[0]
            hi = hi_or_none
            if len({(r[0], r[1]) for r in rents}) > 1:
                warnings.append("multiple_prices")
            if weekly:
                # Converted only because the post says weekly; the conversion is labeled.
                lo = round_half_up(Fraction(lo * 52, 12))
                hi = None if hi is None else round_half_up(Fraction(hi * 52, 12))
                out["rent_converted_from_weekly"] = True
                warnings.append("weekly_rent_converted")
            if lo > MAX_RENT_CENTS or (hi or 0) > MAX_RENT_CENTS:
                warnings.append("rent_out_of_range")
            else:
                out["monthly_rent_cents"] = lo
                out["monthly_rent_high_cents"] = hi
                if hi is not None:
                    warnings.append("rent_range")
            note("monthly_rent_cents", m)
            window = text[max(0, m.start() - 25) : m.end() + 40]
            pp, wu = PER_PERSON.search(window), WHOLE_UNIT.search(window)
            if pp and not wu:
                out["rent_basis"] = "per_person"
            elif wu and not pp:
                out["rent_basis"] = "whole_unit"
            else:
                warnings.append("rent_basis_unclear" if pp and wu else "rent_basis_unknown")

        # Utilities.
        uy, un = UTIL_YES.search(text), UTIL_NO.search(text)
        if uy and not un:
            out["utilities_included"] = "yes"
            note("utilities_included", uy)
        elif un and not uy:
            out["utilities_included"] = "no"
            note("utilities_included", un)
        elif uy and un:
            warnings.append("utilities_conflicting")
        ue = UTIL_EST.search(text)
        if ue:
            out["utilities_estimate_cents"] = int(ue["a"] or ue["b"]) * 100
            note("utilities_estimate_cents", ue)

        # Room, size, occupants.
        if SHARED.search(text):
            out["room_type"] = "shared_bedroom"
        elif PRIVATE.search(text):
            out["room_type"] = "private_bedroom"
        elif STUDIO.search(text):
            out["room_type"] = "other"
        bb = BED_BATH.search(text)
        if bb:
            out["bedrooms"] = int(bb["bd"] or bb["bd2"])
            out["bathrooms"] = float(bb["ba"] or bb["ba2"])
            note("bedrooms", bb)
        else:
            bo = BEDS_ONLY.search(text)
            if bo:
                out["bedrooms"] = int(bo["bd"])
        oc = OCCUPANTS.search(text)
        if oc:
            n = oc["n"].lower()
            out["occupants"] = _WORD_NUM.get(n) or int(n)
            note("occupants", oc)

        # Property and address.
        for pm in PROPERTY_NAME.finditer(text):
            name = " ".join(pm["name"].split())
            words = name.split()
            # Drop leading lowercase filler words picked up by IGNORECASE ("at", "in").
            while words and words[0].lower().strip(",.!:") in LEAD_STOP:
                words = words[1:]
            name = " ".join(words)
            if name and not is_generic(name) and len(words) >= 2:
                out["property_name"] = name
                note("property_name", pm)
                break
        am = ADDRESS.search(text)
        if am:
            out["address"] = am.group(0).rstrip(".")
            note("address", am)

        # Dates. A date without a year is not reliable, so it stays null with a warning.
        def parse_date(m: re.Match[str]) -> tuple[date | None, bool]:
            try:
                if m.re is DATE_WORDS:
                    mon, day, yr = _MONTHS[m["mon"].lower()], int(m["day"]), m["year"]
                else:
                    mon, day, yr = int(m["m"]), int(m["d"]), m["y"]
                if yr is None:
                    return None, True
                y = int(yr) + (2000 if len(yr) == 2 else 0)
                return date(y, mon, day), False
            except ValueError:
                return None, False

        found = sorted(
            [*DATE_WORDS.finditer(text), *DATE_NUM.finditer(text)], key=lambda m: m.start()
        )
        for dm in found:
            before = text[max(0, dm.start() - 25) : dm.start()]
            d, no_year = parse_date(dm)
            target = (
                "available_until"
                if UNTIL_CUE.search(before)
                else "available_from"
                if FROM_CUE.search(before) or "available_from" not in out
                else None
            )
            if target is None or target in out:
                continue
            if no_year:
                if "date_without_year" not in warnings:
                    warnings.append("date_without_year")
                continue
            if d is not None:
                out[target] = d
                note(target, dm)
        if published and isinstance(out.get("available_until"), date):
            if out["available_until"] < published:  # type: ignore[operator]
                warnings.append("listing_already_ended")

        # Confidence: share of key fields found, reduced by warnings.
        key = ["monthly_rent_cents", "rent_basis", "property_name", "room_type"]
        found_n = sum(1 for k in key if out.get(k) not in (None, "unknown"))
        conf = found_n / len(key) - 0.1 * len(
            [w for w in warnings if w not in ("weekly_rent_converted",)]
        )
        if out.get("listing_type", "discussion") != "offer":
            conf = min(conf, 0.5)
        out["confidence"] = round(max(0.0, min(1.0, conf)), 4)
        out["warnings"] = warnings
        out["evidence_spans"] = ev
        return Extraction.model_validate(out)


def validate_extraction(raw: object) -> Extraction | None:
    """Validate output from any extractor (including a future LLM one). Non-conforming -> None."""
    try:
        return Extraction.model_validate(raw)
    except ValueError:
        return None
