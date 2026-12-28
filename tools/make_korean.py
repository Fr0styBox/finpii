"""한국어 사전 자료(src/finpii/korean.dat)를 만든다.

자료: mecab-ko-dic 2.1.1-20180720 (Apache License 2.0, 은전한닢 프로젝트)
  https://bitbucket.org/eunjeon/mecab-ko-dic/downloads/
사람의 이름은 싣지 않는다. 성을 뗀 두 글자가 몇 사람에게 쓰였는지와 성씨의 비율만 센다.

  python tools/make_korean.py mecab-ko-dic-2.1.1-20180720/
"""
import csv
import re
import sys
import zlib
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from finpii.kr import _COMMON  # noqa: E402
from finpii.korean import SUFFIX  # noqa: E402

HANGUL = re.compile(r"[가-힣]+$")


def surfaces(*names, tag=None):
    for name in names:
        with open(Path(sys.argv[1]) / f"{name}.csv", encoding="utf-8") as f:
            for r in csv.reader(f):
                if HANGUL.match(r[0]) and (tag is None or tag(r[4])):
                    yield r[0]


nouns = {w for w in surfaces("NNG", "XR", "MAG", "MAJ", "MM", "IC", "NP", "NNB", "CoinedWord", "Group", "NNP") if 2 <= len(w) <= 4}
nouns |= {w for w in surfaces("Foreign", tag=lambda t: t == "NNG") if 2 <= len(w) <= 5} | {"개인정보", "고객님", "담당자님"}
# '보고+서'처럼 짧은 낱말로 풀이되는 말은 korean.py가 알아서 풀이하므로 뺀다.
nouns = {w for w in nouns if len(w) < 3 or not (len(w) == 4 and w[:2] in nouns and w[2:] in nouns or w[:-1] in nouns and w[-1] in SUFFIX)}
stems = {w for w in surfaces("VV", "VA", "VX")} | {w for w in surfaces("Inflect", tag=lambda t: re.match(r"(?:VV|VA|VX)(?:\+EP)?$", t))}
forms = {w for w in surfaces("Inflect", tag=lambda t: re.match(r"(?:VV|VA|VX)\+.*E[CFTP]", t)) if len(w) <= 4}
endings = {w for w in surfaces("EC", "EF", "ETM", "ETN", "EP") if len(w) <= 5}
people = {w for w in surfaces("Person", "Person-actor") if len(w) == 3 and w[0] in _COMMON}
given = Counter(w[1:] for w in people)
places = {w for w in surfaces("Place-address") if w[-1] in "읍면동리" and len(w) >= 3}
parts = [nouns, stems, forms, endings, {f"{g}{min(n, 99)}" for g, n in given.items() if n >= 3},
         places, {f"{x}{max(1, round(n * 1000 / len(people)))}" for x, n in Counter(w[0] for w in people).items()}]
data = "\n".join(" ".join(sorted(p)) for p in parts).encode()
out = Path(__file__).parent.parent / "src/finpii/korean.dat"
out.write_bytes(zlib.compress(data, 9))
print([len(p) for p in parts], len(data), out.stat().st_size)
