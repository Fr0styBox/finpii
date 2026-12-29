"""Rules for thorough mode (thorough=True).

Reports weak candidates that the default mode drops, all as suspected. Misses less, but raises many more false alarms.
Never confirms anything and has the lowest priority, so it does not change what the default rules find.
"""
from __future__ import annotations

import re
from datetime import date

from .common import valid_date
from .english import MONTHS, NAME, TITLE_WORDS, _CAPS_NAME, _FIRST, _NOT_NAME, _PLACE, _SURNAME_FIRST, _WORD
from .names import NameRule
from .korean import everyday, known_place, name_score, ordinary, strictly_ordinary
from .kr import _GIVEN, _JOSA, _LABEL_WORD, _NOT_NAMES, _TITLE
from .rules import Check, Context, Rule


def _maybe(reason: str) -> Check:
    return lambda m, c: (False, reason)


def _old_date(reason: str) -> Check:
    """A date that could be the birthday of an adult or teenager. Recent dates are treated as business dates and dropped."""
    def check(m: re.Match, c: Context):
        g = m.groupdict()
        y, d = int(g["y"]), int(g["d"])
        mo = MONTHS[g["mon"][:3].lower()] if g.get("mon") else int(g["m"])
        if mo > 12 >= d:
            mo, d = d, mo
        limit = date.today().year - 10
        years = (y,) if y > 99 else (1900 + y, 2000 + y)
        return (False, reason) if any(v <= limit and valid_date(v, mo, d) for v in years) else None
    return check


_ID_KO, _ID_EN = "정체를 알 수 없는 번호", "number of unknown kind"


def _numbers(reason: str) -> tuple[Rule, ...]:
    return (
        # codes with four or more digits mixed with letters, and numbers of seven or more digits
        Rule("UNKNOWN_ID", re.compile(r"(?<![\w.,$€£¥₩/-])(?=(?:[A-Za-z-]{0,12}\d){1})(?:[A-Za-z]{1,5}-?)?\d(?:-?[A-Za-z\d]){5,33}(?![\w]|[.,]\d)"),
             lambda m, c: (False, reason) if sum(ch.isdigit() for ch in m.group()) >= 5 and not re.fullmatch(r"(?:19|20)\d{2}-?\d{2}-?\d{2}", m.group()) else None, 3),
    )


# ── Korean ──────────────────────────────────────────────

def _ko_word(m: re.Match, c: Context) -> str:
    return m.group("v") + re.match(r"[가-힣]{0,12}", c.after(12)).group()


def _ko_name(m: re.Match, c: Context):
    name = m.group("v")
    if name in _NOT_NAMES or _LABEL_WORD.match(name) or everyday(name, _ko_word(m, c)) or name_score(name) < 3000 and ordinary(name):
        return None
    if not all(ch in _GIVEN for ch in name[-2:]):
        return None
    return False, "이름일 수도 있는 낱말"


def _ko_place(m: re.Match, c: Context):
    place, after = m.group("v"), c.after(6)
    if known_place(place) and not strictly_ordinary(place):
        return False, "사전에 있는 지명"
    if re.search(r"[시다하되으라려도니주보지자]면$", place) or strictly_ordinary(place):
        return None
    if not re.match(r"(?:을|를)?\s?(?:소재|거주|인근|부근|근처|관할|일대)", after) and ordinary(place):
        return None
    return False, "지명일 수도 있는 낱말"


_KO_TAIL = r"(?=(?:은|는|이|가|을|를|의|에|에서|으로|로|인데|이며|이고|입니다|이신|까지|부터)?(?:[\s,.():]|$))"

KOREAN: tuple[Rule, ...] = (
    Rule("PERSON", re.compile(rf"(?<![가-힣])(?P<v>[가-힣]{{3,4}}?)(?=(?:\s?{_TITLE})?{_JOSA}?(?![가-힣]))"), _ko_name, 4),
    Rule("ADDRESS", re.compile(rf"(?<![가-힣])(?P<v>[가-힣]{{2,10}}\d{{0,4}}(?:길|읍|면|아파트|빌라|연립|맨션|오피스텔)){_KO_TAIL}"), _ko_place, 6),
    Rule("ADDRESS", re.compile(r"(?<![가-힣])(?P<v>[가-힣]{2,10}(?:\d{0,4}(?:대로|로)|동|리))(?=(?:이|가|로|에|은|는|의|이며|이고|입니다)?\s?(?:인근|부근|근처|일대|소재|지점|주변|관할|내|거주|방문|배송)|(?:로|에)\s)"), _ko_place, 6),
    Rule("BIRTH_DATE", re.compile(r"(?<![\d.-])(?P<y>\d{4}|\d{2})(?:년\s?|[-./]\s?)(?P<m>\d{1,2})(?:월\s?|[-./]\s?)(?P<d>\d{1,2})일?(?![\d-])"), _old_date("생일일 수도 있는 오래된 날짜"), 6),
    *_numbers(_ID_KO),
)

# ── English ─────────────────────────────────────────────

def _en_name(m: re.Match, c: Context):
    v = m.group("v")
    return None if _NOT_NAME.search(v) or TITLE_WORDS.search(v) else (False, "could be a person's name")


ENGLISH: tuple[Rule, ...] = (
    NameRule(_FIRST, _SURNAME_FIRST, (TITLE_WORDS, _PLACE, _NOT_NAME), loose=True),
    Rule("PERSON", re.compile(rf"(?<![A-Za-zÀ-ÿ])(?P<v>{NAME}|{_CAPS_NAME})(?![A-Za-zÀ-ÿ])"), _en_name, 5),
    Rule("PERSON", re.compile(rf"(?:[,;]\s|[,;|\t]|\"|=|:|>)(?P<v>{_WORD})(?=[,;|\"<\t]|\. |$)"), _en_name, 4),
    Rule("PHONE", re.compile(r"(?<![\dA-Za-z.])(?:\+?1[-. ]?)?\(?(?:800|833|844|855|866|877|888|900)\)?[-. ]?\d{3}[-. ]?\d{4}(?![\dA-Za-z])"), _maybe("toll-free number, usually not personal"), 8),
    Rule("PHONE", re.compile(r"(?<![\dA-Za-z.+-])0\d{2,4}[ -]\d{3,4}[ -]?\d{3,4}(?![\dA-Za-z-])"), _maybe("looks like a phone number"), 8),
    Rule("ADDRESS", re.compile(r"(?<![\w.,$€£#-])\d{1,6}[A-Z]?(?:[ ][A-ZÀ-ÖØ-Þ][\w'’.À-ÿ-]{1,24}){2,5}(?:,\s(?:Apt|Suite|Unit|Apartment|Appartamento|Apartado)\.?\s\w{1,6})?"),
         lambda m, c: None if re.match(r"\d{1,6}\s(?:" + "|".join(k.capitalize() for k in MONTHS) + r")", m.group()) or TITLE_WORDS.search(m.group()) else (False, "could be a street address"), 7),
    Rule("BIRTH_DATE", re.compile(r"(?<![\d.-])(?P<y>\d{4})[-/](?P<m>\d{1,2})[-/](?P<d>\d{1,2})(?![\d-])"), _old_date("old date, could be a date of birth"), 6),
    Rule("BIRTH_DATE", re.compile(r"(?<![\d.-])(?P<d>\d{1,2})[-/](?P<m>\d{1,2})[-/](?P<y>\d{4})(?![\d-])"), _old_date("old date, could be a date of birth"), 6),
    Rule("BIRTH_DATE", re.compile(r"(?<![A-Za-z])(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}\.?\s(?P<d>\d{1,2})(?:st|nd|rd|th)?,?\s(?P<y>\d{4})(?!\d)", re.I), _old_date("old date, could be a date of birth"), 6),
    Rule("BIRTH_DATE", re.compile(r"(?<!\d)(?P<d>\d{1,2})(?:st|nd|rd|th)?[\s-](?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}\.?,?[\s-](?P<y>\d{4})(?!\d)", re.I), _old_date("old date, could be a date of birth"), 6),
    Rule("CARD", re.compile(r"(?<![\w.-])[2-6]\d{12,18}(?![\w-])"), _maybe("length of a card number"), 4),
    *_numbers(_ID_EN),
)
