from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Literal

from . import kr, kr_profile, sg, thorough as _thorough, uk, us
from .common import IDENTITY
from .files import read_file
from .llm import LLM, ChatLLM, find_missed, judge_suspects
from .policy import Policy
from .redact import redact_file as _redact_file
from .rules import Match, Rule
from .tables import find_tables
from .types import Entity, Result, Status

Mode = Literal["rules", "hybrid", "llm"]
PACKS: dict[str, tuple[Rule, ...]] = {"kr": (*kr.RULES, *kr_profile.RULES), "sg": sg.RULES, "uk": uk.RULES, "us": us.RULES}
THOROUGH = {"kr": (*_thorough.KOREAN, *kr_profile.WEAK), "sg": _thorough.ENGLISH, "uk": _thorough.ENGLISH, "us": _thorough.ENGLISH}
ALIASES = {"gb": "uk", "usa": "us"}

# 전각 숫자·영문·기호와 여러 대시·공백을 1:1로 바꾼다. 길이가 같아 위치가 유지된다.
_WIDTH = {c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)}
_WIDTH.update({c: ord("-") for c in (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212, 0xFE63)})
_WIDTH.update({c: ord(" ") for c in (0x00A0, 0x2002, 0x2003, 0x2009, 0x202F, 0x3000)})


@dataclass
class _Normalized:
    text: str
    offsets: list[int] | None  # None이면 원문과 위치가 같다

    def span(self, start: int, end: int) -> tuple[int, int]:
        if self.offsets is None:
            return start, end
        return self.offsets[start], self.offsets[end]


def _is_jamo_tail(c: str) -> bool:
    return "\u1160" <= c <= "\u11ff" or unicodedata.combining(c) != 0


def _normalize(text: str) -> _Normalized:
    if unicodedata.is_normalized("NFC", text):
        return _Normalized(text.translate(_WIDTH), None)
    # macOS 파일 등에서 오는 풀어쓴 한글(NFD)을 합치고 원문 위치를 기억한다.
    out: list[str] = []
    offsets: list[int] = []
    i = 0
    while i < len(text):
        j = i + 1
        while j < len(text) and _is_jamo_tail(text[j]):
            j += 1
        for c in unicodedata.normalize("NFC", text[i:j]):
            out.append(c)
            offsets.append(i)
        i = j
    offsets.append(len(text))
    return _Normalized("".join(out).translate(_WIDTH), offsets)


def _repeat_names(text: str, matches: list[Match]) -> list[Match]:
    """한 번 확정된 이름은 같은 문서의 다른 곳에서도 이름으로 본다."""
    names = {text[m.start:m.end] for m in matches if m.type == "PERSON" and m.confirmed}
    names = {n for n in names if (len(n) >= 3 if "가" <= n[0] <= "힣" else " " in n)}
    if not names:
        return []
    pattern = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    return [Match("PERSON", m.start(), m.end(), True, "문서의 다른 곳에서 확정된 이름", 48)
            for m in re.finditer(rf"(?<![가-힣A-Za-z])(?:{pattern})(?![A-Za-z])", text)]


def _resolve(matches: Iterable[Match]) -> list[Match]:
    """겹치는 후보 중 확정, 우선순위, 길이 순으로 하나만 남긴다."""
    ranked = sorted(matches, key=lambda m: (not m.confirmed, -m.priority, m.start - m.end, m.start))
    # 남긴 후보끼리는 겹치지 않으므로, 시작 위치 순으로 두면 양옆만 비교하면 된다.
    kept: list[Match] = []
    starts: list[int] = []
    for m in ranked:
        i = bisect_left(starts, m.start)
        if (i == 0 or kept[i - 1].end <= m.start) and (i == len(kept) or m.end <= starts[i]):
            kept.insert(i, m)
            starts.insert(i, m.start)
    return kept


# 주소 뒤에 이어지는 부분: ' (성건동)', ', London, SE1 1BB, UK'
_ADDRESS_TAIL = {
    "ko": re.compile(r"\s?\([가-힣\d][가-힣A-Za-z\d ,]{1,24}\)"),
    "en": re.compile(r"(?:,?[ ](?:Apt|Apartment|Unit|Suite|Ste)\.?[ ][A-Z\d]{1,5}(?![\w-])|[ ]\d{1,4}[A-Z]?(?=[.,;\n]|$))?(?:,?[ ](?:West|East|North|South|[NSEW]{1,2})(?![A-Za-z]))?(?:,[ ]?(?:\d{4,5}(?![\d-])|[A-Z]{1,2}\d[A-Z\d]?[ ]\d[A-Z]{2}|[A-Z]\d[A-Z][ ]?\d[A-Z]\d"
                     r"|[A-ZÀ-ÖØ-Þ][\w'’.À-ÿ-]{1,24}(?:[ ][A-ZÀ-ÖØ-Þ][\w'’.À-ÿ-]{0,24}){0,2}(?:[ ]\d{5}(?:-\d{4})?|[ ][A-Z]{1,2}\d[A-Z\d]?[ ]\d[A-Z]{2})?)(?![A-Za-z\d])){0,4}"),
}


def _extend_addresses(text: str, kept: list[Match], language: str) -> list[Match]:
    """주소를 뒤따르는 동 이름, 도시, 우편번호까지 넓힌다. 다음 항목과는 겹치지 않게 한다."""
    out: list[Match] = []
    for i, m in enumerate(kept):
        if out and m.start < out[-1].end:
            continue  # 꼼꼼히 찾기의 약한 후보가 주소에 포함됐다
        if m.type == "ADDRESS":
            following = next((k.start for k in kept[i + 1:i + 8] if k.confirmed or k.priority >= 10), len(text))
            tail = _ADDRESS_TAIL[language].match(text, m.end, min(following, m.end + 120))
            if tail and tail.end() > m.end:
                m = m._replace(end=tail.end())
        out.append(m)
    return out


class Scanner:
    """여러 문서에 재사용할 수 있는 스캐너. 상태를 바꾸지 않아 스레드 간 공유가 가능하다.

    country: kr(한국), sg(싱가포르), uk(영국, gb도 가능), us(미국). 규칙과 기본 등급 정책이 함께 바뀐다.
    mode:
      rules  - 규칙만 사용. 네트워크를 쓰지 않는다.
      hybrid - 규칙이 '의심'으로 분류한 항목만 LLM이 판단한다.
      llm    - hybrid에 더해, 규칙이 놓친 항목도 LLM이 찾는다. 새로 찾은 항목은 '의심'이다.
    thorough: 근거가 약한 후보도 모두 '의심'으로 올린다. 놓치는 것이 줄지만 오탐이 크게 늘어난다.
    """

    def __init__(self, country: str = "kr", policy: Policy | None = None, mode: Mode = "rules",
                 llm: LLM | str | None = None, extra_rules: Iterable[Rule] = (), thorough: bool = False):
        country = ALIASES.get(country.lower(), country.lower())
        if country not in PACKS:
            raise ValueError(f"지원하지 않는 국가입니다: {country} (지원: {', '.join(PACKS)})")
        if mode not in ("rules", "hybrid", "llm"):
            raise ValueError(f"알 수 없는 mode입니다: {mode}")
        if mode != "rules" and llm is None:
            raise ValueError(f"mode='{mode}'에는 llm이 필요합니다")
        self.policy = policy or Policy.builtin(country)
        self.country = country
        self.mode, self.llm = mode, ChatLLM.choose(llm) if isinstance(llm, str) else llm
        self.rules = (*PACKS[country], *(THOROUGH[country] if thorough else ()), *extra_rules)
        unknown = {r.type for r in self.rules} - self.policy.types.keys()
        if unknown:
            raise ValueError(f"정책에 등급이 없는 유형입니다: {sorted(unknown)}")

    def scan(self, text: str) -> Result:
        norm = _normalize(text)
        found = [m for rule in self.rules if not rule.needs_identity for m in rule.find(norm.text, ())]
        found += find_tables(norm.text, set(self.policy.types), self.policy.language == "ko")
        found += _repeat_names(norm.text, _resolve(found))
        identities = [(m.start, m.end) for m in _resolve(found) if m.confirmed and m.type in IDENTITY]
        found += [m for rule in self.rules if rule.needs_identity for m in rule.find(norm.text, identities)]

        entities = []
        for m in _extend_addresses(norm.text, _resolve(found), "ko" if self.country == "kr" else "en"):
            start, end = norm.span(m.start, m.end)
            e = Entity(m.type, start, end, text[start:end],
                       Status.CONFIRMED if m.confirmed else Status.SUSPECTED, m.reason)
            self.policy.apply(e)
            entities.append(e)
        result = Result(text, entities, self.policy.id)
        if self.llm is not None and self.mode != "rules":
            judge_suspects(result, self.llm, self.policy)
            if self.mode == "llm":
                find_missed(result, self.llm, self.policy)
        return result

    def scan_file(self, path: str | Path) -> Result:
        """PDF, 엑셀, 워드, 한글 등의 파일에서 텍스트를 뽑아 검사한다.

        위치(start, end)와 redact()는 원본 파일이 아니라 뽑아낸 텍스트(result.text) 기준이다.
        읽지 못한 부분(스캔한 쪽, 그림)은 result.warnings에 남는다.
        """
        document = read_file(path)
        result = self.scan(document.text)
        result.warnings[:0] = document.warnings
        return result


    def redact_file(self, path: str | Path, output: str | Path, levels: Iterable[int] = (1, 2, 3), include_suspected: bool = True,
                    overwrite: bool = False, dpi: int = 200) -> Result:
        """원본 서식을 살린 채 가려서 output에 저장한다. 원본은 바꾸지 않는다.

        txt, csv, json, html, docx, xlsx, pptx, hwpx, pdf를 지원한다. PDF에서 가린 쪽은 그림이 된다(dpi는 그 해상도).
        저장하기 전에 다시 읽어 확인하고, 가린 값이 남아 있으면 저장하지 않고 RedactionError를 낸다.
        그림 속 글자처럼 가리지 못한 부분은 result.warnings에 남는다.
        """
        return _redact_file(self.scan, path, output, levels, include_suspected, overwrite, dpi)


def scan_file(path: str | Path, **options) -> Result:
    """파일 하나를 검사한다. 옵션은 :class:`Scanner`와 같다."""
    return Scanner(**options).scan_file(path)


def scan(text: str, **options) -> Result:
    """한 번만 쓸 때의 지름길. 옵션은 :class:`Scanner`와 같다."""
    return Scanner(**options).scan(text)


def redact_file(path: str | Path, output: str | Path, levels: Iterable[int] = (1, 2, 3), include_suspected: bool = True, overwrite: bool = False,
                dpi: int = 200, **options) -> Result:
    """파일의 개인정보를 가려 새 파일로 저장한다. :meth:`Scanner.redact_file`과 같다."""
    return Scanner(**options).redact_file(path, output, levels, include_suspected, overwrite, dpi)
