"""Measure how much religion, height and weight, education and gender is found in chat written by people (KDPII).

Data: https://zenodo.org/records/10968609 (CC BY 4.0)
An overlapping find of the same kind counts as right. Location, family, hobbies and cookies have no answers, so every find counts as wrong.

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
print(f"{len(rows):,} sentences")
for name, scanner in (("default", Scanner("kr")), ("thorough", Scanner("kr", thorough=True))):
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
    print(f"\n{name}: {right} of {found} finds are right ({right / max(found, 1):.0%})")
    for kind, total in seen.most_common():
        print(f"  {kind:10} found {hit[kind] / total:.0%} ({hit[kind]}/{total})")
