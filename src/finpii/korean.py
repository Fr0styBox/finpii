"""Tell whether a Korean word is an ordinary word or a person's name.

Two things are weighed against each other.
  Can it be read as an ordinary word?  a dictionary word, word + particle, word + 하다/되다, verb + ending
  Is it common as a name?              how often the two syllables after the surname are used as a given name
'이정은' can also be read as '이정+은', but '정은' is a common given name, so it stays. '내용은' (the contents) is dropped.
"""
from __future__ import annotations

import re
import zlib
from functools import lru_cache
from pathlib import Path

_JOSA = re.compile(r"(?:은|는|이|가|을|를|의|에|도|만|과|와|로|으로|에서|에게|에게서|에는|에도|에서는|에서도|으로는|으로도|으로서|로서|로써|으로써|께|께서|까지|까지는|부터|부터는|처럼|보다|마다|이나|나|이라|이란|란|라는|이라는|이며|며|이고|이고요|이나마|인|인데|인지|인가요|일|임을|임|입니다|입니까|이에요|예요|이었|였|들|들이|들은|들을|들의|들께|별|별로|및|등|등을|등의|하고|이랑|랑|밖에|뿐|조차|이라도|라도|라고|이라고|만요|만이라도)$")
_DOING = re.compile(r"[가-힣]{2,8}하(?:여|고|였|는|며|기|지|게|면|려|도록)[가-힣]{0,6}$")
_HADA = re.compile(r"(?:하(?=[가-힣])|한|할|함|해|했|합|된|되|될|됨|됐|됩|돼|시키|시킨|시켜|드리|드린|드립|드려|드렸|스러|스런|스럽|로운|로이|히|당한|당하|받은|받는|받을|없이|없는|있는|있음|있게|적|적인|적으)[가-힣]{0,8}$")
_CORE = re.compile(r"(?:은|는|이|가|을|를|의|에|도|과|와|으로|인|된|한|하여|하는)$")
_IS = re.compile(r"(?:이며|이고|이면|이나|이라|이라서|이라고|이라는|이므로|이지만|인데|인지|이었|였)$")
SUFFIX = "서증장료금비율률액표권부과실팀처국원자인사별용형상중간후전내외일시분점측차적성화기물품건지란함증명제단관수"


@lru_cache(maxsize=1)
def _data():
    parts = zlib.decompress((Path(__file__).parent / "korean.dat").read_bytes()).decode().split("\n")
    nouns, stems, forms, endings, given, places, surnames = (p.split() for p in parts)
    return (frozenset(nouns), frozenset(stems), frozenset(forms), frozenset(endings),
            {g[:2]: int(g[2:]) for g in given}, frozenset(places), {x[0]: int(x[1:]) for x in surnames})


def _noun(w: str) -> bool:
    nouns = _data()[0]
    return (w in nouns or len(w) >= 3 and w[:-1] in nouns and w[-1] in SUFFIX
            or any(w[:i] in nouns and w[i:] in nouns for i in range(2, len(w) - 1)))


@lru_cache(maxsize=65536)
def ordinary(word: str) -> bool:
    """Check whether one space-separated chunk can be read as ordinary words."""
    if len(word) > 14:
        return False
    if _noun(word) or _DOING.match(word) or word[1:] == "마다" or word[0] in "재각매타차" and len(word) > 2 and word[1:] in _data()[0]:
        return True
    for i in range(2, len(word)):
        if (_JOSA.match(word, i) or _HADA.match(word, i)) and _noun(word[:i]):
            return True
    _, stems, forms, endings, *_ = _data()
    if word in forms:
        return True
    for i in range(1, len(word)):
        head, tail = word[:i], word[i:]
        if head in stems and _ending(tail, endings) or head in forms and (tail in endings or _JOSA.match(tail) or i > 1 and (tail in forms or tail[0] in stems and _ending(tail[1:], endings))):
            return True
    return False


def _ending(tail: str, endings: frozenset[str]) -> bool:
    if len(tail) > 1 and tail[-1] in "은는이가을를의에도과와" and tail[-2] in "음기임함":
        tail = tail[:-1]
    return bool(tail) and (tail in endings or tail in ("음", "기") or tail[0] in "시으았었겠셨" and any(tail[:k] in endings and tail[k:] in endings for k in range(1, len(tail))))


def strictly_ordinary(word: str) -> bool:
    """Is it a dictionary word, with at most a basic particle attached? Used when there is a name cue nearby."""
    nouns = _data()[0]
    return word in nouns or any(word[:i] in nouns and _CORE.match(word, i) for i in range(2, len(word)))


def noun_is(name: str, word: str) -> bool:
    """Is the chunk word a dictionary word plus 'is', as in 대상이며, 대상이고 or 대상임? Names such as 이정임 also end in 임, so surnames and given names in real use are kept."""
    if name_score(name) < 100 and any(word[:i] in _data()[0] and _IS.match(word, i) for i in range(2, len(word))):
        return True
    return len(name) == 3 and name[2] == "임" and name[:2] in _data()[0] and name_score(name) < 1


def noun_like(name: str) -> bool:
    """Is it a dictionary word plus one syllable, such as 사무용, 상담실 or 경고장, and rare as a name?"""
    return not name.startswith(_TWO_LETTER_SURNAMES) and name_score(name) < 100 and given_count(name) < 3 and _noun(name)


def given_count(name: str) -> int:
    return _data()[4].get(name[1:], 0)


def name_score(name: str) -> float:
    """Score how common a name is, from the surname's share (per thousand) and how often the given name is used. Common Kim or Lee names score over 1000."""
    return _data()[6].get(name[0], 0) * _data()[4].get(name[1:], 0) if len(name) == 3 else 0


def known_place(word: str) -> bool:
    return word in _data()[5]


_TWO_LETTER_SURNAMES = ("남궁", "황보", "제갈", "사공", "선우", "서문", "독고", "동방", "망절", "어금", "강전", "장곡", "소봉", "무본", "황목")


def everyday(name: str, word: str, cue: bool = False) -> bool:
    """Does the chunk word, which contains the candidate name, look more like ordinary words than a name? cue means there is a name cue nearby."""
    if len(name) == 4 and name.startswith(_TWO_LETTER_SURNAMES):
        return False
    score = name_score(name)
    if cue:
        return score < 100 and strictly_ordinary(word)
    return score < 400 and ordinary(word)
