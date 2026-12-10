"""Name and address normalization shared by redaction, extraction and entity resolution."""

from __future__ import annotations

import re
import unicodedata

PROPERTY_SUFFIXES = (
    "apartments",
    "apartment homes",
    "apartment",
    "apts",
    "apt",
    "place",
    "village",
    "commons",
    "lofts",
    "residences",
    "residence",
    "townhomes",
    "townhouses",
    "flats",
    "suites",
    "court",
    "courts",
    "gardens",
    "crossing",
    "landing",
    "park",
    "point",
    "pointe",
    "square",
    "station",
    "terrace",
    "towers",
    "heights",
    "ridge",
    "row",
    "house",
    "homes",
    "living",
    "on campus",
)
PROPERTY_SUFFIX_WORDS = {w for s in PROPERTY_SUFFIXES for w in s.split()}
# Words that are too generic to identify a property on their own (never merge on these).
GENERIC_NAMES = {
    "",
    "apartment",
    "apartments",
    "apt",
    "apts",
    "the apartments",
    "house",
    "home",
    "homes",
    "townhome",
    "townhouse",
    "studio",
    "room",
    "condo",
    "duplex",
    "campus",
    "on campus",
    "utd",
    "near utd",
    "university",
    "student housing",
    "complex",
    "place",
    "village",
    "the",
}
_STRIP_WORDS = {"the", "at", "of", "apartments", "apartment", "homes", "apts", "apt"}
ADDRESS_ABBREV = {
    "street": "st",
    "road": "rd",
    "drive": "dr",
    "avenue": "ave",
    "boulevard": "blvd",
    "parkway": "pkwy",
    "lane": "ln",
    "court": "ct",
    "circle": "cir",
    "place": "pl",
    "highway": "hwy",
    "north": "n",
    "south": "s",
    "east": "e",
    "west": "w",
    "suite": "ste",
    "apartment": "apt",
    "unit": "apt",
    "#": "apt",
}


def _ascii(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def normalize_name(name: str) -> str:
    """'The Example Apartments!' -> 'example'. Used for alias matching."""
    words = re.sub(r"[^a-z0-9 ]+", " ", _ascii(name).lower()).split()
    kept = [w for w in words if w not in _STRIP_WORDS]
    return " ".join(kept or words)


def is_generic(name: str | None) -> bool:
    if name is None:
        return True
    n = re.sub(r"[^a-z0-9 ]+", " ", _ascii(name).lower()).strip()
    n = " ".join(n.split())
    return n in GENERIC_NAMES or normalize_name(name) in GENERIC_NAMES


def normalize_address(address: str | None) -> str | None:
    """'1200 Example Street, Apt #4, Richardson TX' -> '1200 example st'. Unit numbers dropped."""
    if not address:
        return None
    a = _ascii(address).lower()
    a = re.split(r",|\b(?:apt|unit|ste|suite|#)\b", a)[0]
    words = re.sub(r"[^a-z0-9 ]+", " ", a).split()
    out = [ADDRESS_ABBREV.get(w, w) for w in words]
    return " ".join(out) or None
