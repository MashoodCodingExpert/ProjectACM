"""Remove private contact details from housing post text before anything is stored (spec 4.2).

Deterministic and conservative: when in doubt, redact. The original text never leaves the
caller; only the redacted text and counts of what was removed are returned.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.services.housing.normalize import PROPERTY_SUFFIX_WORDS

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# "name at gmail dot com" style obfuscation
EMAIL_SPELLED = re.compile(
    r"\b[A-Za-z0-9._%+-]+\s*(?:\(|\[)?\s*at\s*(?:\)|\])?\s*[A-Za-z0-9-]+\s*"
    r"(?:\(|\[)?\s*dot\s*(?:\)|\])?\s*(?:com|net|org|edu|io)\b",
    re.IGNORECASE,
)
# Phone numbers: 10 digits with optional +1 and any common separators, or 7 digits.
PHONE = re.compile(
    r"(?<![\d$])(?:\+?1[\s.\-]*)?(?:\(\s*\d{3}\s*\)|\d{3})[\s.\-]*\d{3}[\s.\-]*\d{4}(?!\d)"
)
PHONE_7 = re.compile(r"(?<![\d$.,])\b\d{3}[\-.]\d{4}\b(?!\d)")
HANDLE = re.compile(r"(?<![\w@])@[A-Za-z0-9_.]{2,30}\b")
SOCIAL_URL = re.compile(
    r"https?://(?:www\.)?(?:facebook|fb|instagram|wa\.me|t\.me|twitter|x|linkedin|snapchat|"
    r"tiktok)\.(?:com|me)/\S+",
    re.IGNORECASE,
)
_NAME_WORD = r"[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)?"
_TRIGGERS = (
    r"contact|call|text|txt|message|msg|dm|pm|email|e-mail|whatsapp|reach out to|ask for|"
    r"talk to|speak (?:to|with)|my name is|i am|i'm|this is|thanks|thank you|regards|cheers|"
    r"landlord|owner|roommate|roomie|manager|leasing agent|agent"
)
NAME_AFTER_TRIGGER = re.compile(
    rf"\b(?P<trigger>{_TRIGGERS})\b[\s,:!.\-–—]+(?:me\s*,?\s*)?(?:(?:mr|mrs|ms|miss|dr)\.?\s+)?"
    rf"(?P<name>{_NAME_WORD}(?:\s+{_NAME_WORD})?)",
    re.IGNORECASE,
)
SIGN_OFF = re.compile(
    rf"(?m)(?:^|[.!?]\s+)\s*(?:[-~–—]+\s*)(?P<name>{_NAME_WORD}(?:\s+{_NAME_WORD})?)\s*$"
)
# Capitalized words that are not names even when they follow a trigger word.
NOT_NAMES = {
    "me",
    "us",
    "the",
    "a",
    "an",
    "if",
    "for",
    "asap",
    "now",
    "today",
    "anytime",
    "anyone",
    "interested",
    "available",
    "here",
    "there",
    "below",
    "above",
    "office",
    "leasing",
    "utd",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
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
    "jan",
    "feb",
    "mar",
    "apr",
    "jun",
    "jul",
    "aug",
    "sep",
    "sept",
    "oct",
    "nov",
    "dec",
    "looking",
    "please",
    "with",
    "on",
    "at",
    "in",
    "via",
    "or",
    "and",
    "more",
    "details",
    "info",
    "questions",
    "apartments",
    "apartment",
    "apt",
    "room",
    "rent",
    "you",
    "all",
    "everyone",
    "guys",
    "y'all",
    "yall",
    "great",
    "good",
    "happy",
    "glad",
    "excited",
    "moving",
    "graduating",
    "leaving",
    "subleasing",
    "subletting",
    "selling",
    "renting",
}


@dataclass
class Redaction:
    text: str
    removed: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.removed.values())


def _sub(pattern: re.Pattern[str], token: str, text: str, counts: dict[str, int], key: str) -> str:
    def repl(_m: re.Match[str]) -> str:
        counts[key] = counts.get(key, 0) + 1
        return token

    return pattern.sub(repl, text)


def redact(text: str) -> Redaction:
    counts: dict[str, int] = {}
    out = text.replace("\r\n", "\n")
    out = _sub(SOCIAL_URL, "[link removed]", out, counts, "link")
    out = _sub(EMAIL, "[email removed]", out, counts, "email")
    out = _sub(EMAIL_SPELLED, "[email removed]", out, counts, "email")
    out = _sub(PHONE, "[phone removed]", out, counts, "phone")
    out = _sub(PHONE_7, "[phone removed]", out, counts, "phone")
    out = _sub(HANDLE, "[handle removed]", out, counts, "handle")

    def name_repl(m: re.Match[str]) -> str:
        words = m.group("name").split()
        kept: list[str] = []
        for w in words:
            if w.lower() in NOT_NAMES or not w[0].isupper():
                break
            kept.append(w)
        if not kept:
            return m.group(0)
        # "Contact Example Apartments" names a property, not a person.
        after = m.string[m.start("name") :].split()
        if (
            len(after) > len(kept)
            and after[len(kept)].lower().strip(".,!") in PROPERTY_SUFFIX_WORDS
        ):
            return m.group(0)
        if any(w.lower() in PROPERTY_SUFFIX_WORDS for w in words):
            return m.group(0)
        counts["name"] = counts.get("name", 0) + 1
        start = m.start("name") - m.start()
        name_text = " ".join(kept)
        whole = m.group(0)
        return whole[:start] + "[name removed]" + whole[start + len(name_text) :]

    out = NAME_AFTER_TRIGGER.sub(name_repl, out)

    def sign_off_repl(m: re.Match[str]) -> str:
        if m.group("name").split()[0].lower() in NOT_NAMES:
            return m.group(0)
        counts["name"] = counts.get("name", 0) + 1
        return m.group(0).replace(m.group("name"), "[name removed]")

    out = SIGN_OFF.sub(sign_off_repl, out)
    return Redaction(out.strip(), counts)
