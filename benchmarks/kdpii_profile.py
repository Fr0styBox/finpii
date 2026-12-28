"""사람이 쓴 대화(KDPII)에서 종교, 키·몸무게, 학력, 성별을 얼마나 찾는지 잰다.

데이터: https://zenodo.org/records/10968609 (CC BY 4.0)
같은 종류로 겹치게 찾으면 맞은 것으로 센다. 위치, 가족, 취미, 쿠키는 정답이 없어, 찾으면 모두 틀린 것으로 센다.

  python benchmarks/kdpii_profile.py test.json
"""
import json
import sys
from collections import Counter

from finpii import Scanner

GOLD = {"OGG_RELIGION": "SENSITIVE", "QT_LENGTH": "BODY", "QT_WEIGHT": "BODY",
        "OGG_EDUCATION": "EDUCATION", "FD_MAJOR": "EDUCATION", "QT_GRADE": "EDUCATION", "CV_SEX": "GENDER"}
TYPES = {*GOLD.values(), "LOCATION", "BIOMETRIC", "FAMILY", "HOBBY", "WEB_TRACE"}

with open(sys.argv[1], encoding="utf-8") as f:
    rows = json.load(f)
print(f"문장 {len(rows):,}건")
for name, scanner in (("기본", Scanner("kr")), ("꼼꼼히", Scanner("kr", thorough=True))):
    seen, hit, right, found = Counter(), Counter(), 0, 0
    for r in rows:
        gold = [(GOLD[p["label"]], p["begin"], p["end"]) for p in r["PII_set"] if p["label"] in GOLD]
        mine = [(e.type, e.start, e.end) for e in scanner.scan(r["sentence"]).entities if e.type in TYPES]
        same = lambda a, b: a[0] == b[0] and a[1] < b[2] and b[1] < a[2]
        for g in gold:
            seen[g[0]] += 1
            hit[g[0]] += any(same(g, m) for m in mine)
        found += len(mine)
        right += sum(any(same(g, m) for g in gold) for m in mine)
    print(f"\n{name}: 찾은 {found}건 중 {right}건 맞음 ({right / max(found, 1):.0%})")
    for kind, total in seen.most_common():
        print(f"  {kind:10} 찾음 {hit[kind] / total:.0%} ({hit[kind]}/{total})")
